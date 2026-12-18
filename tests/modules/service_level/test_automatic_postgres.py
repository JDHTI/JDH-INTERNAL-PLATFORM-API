"""Opt-in: the automatic reasons of both service levels on PostgreSQL migrated to head (0134).

Runs with ``COSTS_TEST_DATABASE_URL`` (never the shared database). The lines are fulfilled in
2001 and their keys and references are tagged, so the test only ever looks at its own rows.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from itertools import count
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.infrastructure.database import Database
from app.modules.identity.domain.principal import Principal
from app.modules.service_level.application.access import ServiceLevelAccess
from app.modules.service_level.application.service import ServiceLevelService
from app.modules.service_level.domain.automatic import MTO, MTS, SalesFrequency
from app.modules.service_level.domain.entities import Bands, Cuts, LineFilters
from app.modules.service_level.infrastructure.models import (
    ServiceLevelLineModel,
    ServiceLevelSupplyRunModel,
    ServiceLevelSupplyTypeModel,
)
from app.modules.service_level.infrastructure.repository import SqlAlchemyServiceLevelRepository
from app.modules.supplier_service_level.domain.entities import SHORTAGE
from app.modules.supplier_service_level.infrastructure.models import (
    SupplierSlLineMarkModel,
    SupplierSlLineModel,
)
from app.modules.supplier_service_level.infrastructure.repository import (
    SqlAlchemySupplierServiceLevelRepository,
)
from tests.modules.service_level.fakes import FakePolicy, FakeSales, FakeSource
from tests.modules.service_level.fakes import line as sale_line
from tests.modules.supplier_service_level.fakes import line as purchase_line

pytestmark = pytest.mark.skipif(
    not os.getenv("COSTS_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

PERSON = Principal(uuid4(), "abastecimiento@jdh.com.co", "Abastecimiento", False)
TODAY = date(2001, 6, 10)
MAY = date(2001, 5, 1)
NOW = datetime(2026, 12, 18, 15, tzinfo=UTC)


@pytest.fixture
async def world():
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    tag = uuid4().hex[:8]
    try:
        yield database, tag
    finally:
        async with database.session_factory() as session, session.begin():
            await session.execute(
                delete(ServiceLevelLineModel).where(ServiceLevelLineModel.line_key.startswith(tag))
            )
            await session.execute(
                delete(SupplierSlLineModel).where(SupplierSlLineModel.line_key.startswith(tag))
            )
            await session.execute(
                delete(ServiceLevelSupplyTypeModel).where(
                    ServiceLevelSupplyTypeModel.sku.startswith(tag)
                )
            )
            await session.execute(
                delete(ServiceLevelSupplyRunModel).where(
                    ServiceLevelSupplyRunModel.period_from < date(2002, 1, 1)
                )
            )
        await database.dispose()


async def _shortage(database: Database, key: str) -> tuple[str | None, bool] | None:
    async with database.session_factory() as session:
        mark = await session.scalar(
            select(SupplierSlLineMarkModel).where(SupplierSlLineMarkModel.line_key == key)
        )
    if mark is None or mark.shortage_reason_id is None:
        return None
    return mark.shortage_by, mark.shortage_automatic


async def test_out_of_stock_is_given_and_taken_away_in_sql(world) -> None:
    database, tag = world
    repository = SqlAlchemySupplierServiceLevelRepository(database)
    short = purchase_line(f"{tag}-short", sku=f"{tag}a", received="6", fulfilled_on=MAY)
    nothing = purchase_line(f"{tag}-none", sku=f"{tag}b", received="0", fulfilled_on=MAY)
    full = purchase_line(f"{tag}-full", sku=f"{tag}c", fulfilled_on=MAY)
    manual = purchase_line(f"{tag}-manual", sku=f"{tag}d", received="2", fulfilled_on=MAY)
    await repository.store_lines(MAY, MAY, [short, nothing, full, manual], NOW)
    other = next(r for r in await repository.reasons(SHORTAGE) if r.code == "incumplido")
    await repository.set_reasons(SHORTAGE, [manual.line_key], other.id, PERSON.email, NOW)

    await repository.refresh_automatic_shortage("agotado", "Automático: prueba", NOW)

    assert await _shortage(database, short.line_key) == ("Automático: prueba", True)
    assert await _shortage(database, nothing.line_key) is None
    assert await _shortage(database, full.line_key) is None
    assert await _shortage(database, manual.line_key) == (PERSON.email, False)
    # Run again: nothing changes.
    assert await repository.refresh_automatic_shortage("agotado", "x", NOW) == (0, 0)

    # The rest arrived: the automatic reason goes away (and the empty mark with it).
    arrived = purchase_line(f"{tag}-short", sku=f"{tag}a", fulfilled_on=MAY)
    await repository.store_lines(MAY, MAY, [arrived, nothing, full, manual], NOW)
    given, taken = await repository.refresh_automatic_shortage("agotado", "x", NOW)
    assert taken >= 1
    assert await _shortage(database, short.line_key) is None
    assert await _shortage(database, manual.line_key) == (PERSON.email, False)


async def test_the_sales_orders_take_the_supplier_and_mto_reasons_in_sql(world) -> None:
    database, tag = world
    suppliers = SqlAlchemySupplierServiceLevelRepository(database)
    repository = SqlAlchemyServiceLevelRepository(database)
    out, mto, stock, manual = (f"{tag}{name}" for name in ("o", "m", "s", "h"))
    # The supplier delivered part of «out» in C.O. 003 in May.
    await suppliers.store_lines(
        MAY,
        MAY,
        [purchase_line(f"{tag}-p1", co="003", sku=out, received="4", fulfilled_on=MAY)],
        NOW,
    )
    await suppliers.refresh_automatic_shortage("agotado", "Automático", NOW)
    ticks = count()
    service = ServiceLevelService(
        repository,
        FakeSource(
            sale_line(f"{tag}-out", day=date(2001, 5, 20), sku=out, dispatched="0"),
            sale_line(f"{tag}-mto", day=date(2001, 5, 20), sku=mto, dispatched="0"),
            sale_line(f"{tag}-stock", day=date(2001, 5, 20), sku=stock, dispatched="0"),
            sale_line(f"{tag}-manual", day=date(2001, 5, 20), sku=mto, dispatched="0"),
        ),
        ServiceLevelAccess(FakePolicy(True), FakePolicy(read=True)),
        cuts=Cuts(),
        bands=Bands(),
        class_months=2,
        sync_days=60,
        start_date=date(2001, 5, 1),
        max_range_days=370,
        today=lambda: TODAY,
        clock=lambda: NOW + timedelta(seconds=next(ticks)),
        sales=FakeSales(
            SalesFrequency("003", stock, 4, "ARROZ"),
            SalesFrequency("003", out, 4, "CAFE"),
            SalesFrequency("003", f"{tag}t", 4, "PA19 31712324TALLER"),
        ),
    )
    await service.sync()
    error = next(r for r in await repository.reasons() if r.code == "error-digitacion")
    await repository.set_reasons([f"{tag}-manual"], error.id, None, PERSON.email, NOW)

    await service.refresh_automatic_reasons(MAY)

    found = await repository.lines_by_key(
        [f"{tag}-out", f"{tag}-mto", f"{tag}-stock", f"{tag}-manual"]
    )
    names = {key: row.reason.name if row.reason else None for key, row in found.items()}
    assert names == {
        f"{tag}-out": "AGOTADO PROVEEDOR",
        f"{tag}-mto": "PENDIENTE POR ENCARGO (MTO)",
        f"{tag}-stock": None,
        f"{tag}-manual": "ERROR DIGITACION",
    }
    assert found[f"{tag}-out"].reason_automatic
    assert not found[f"{tag}-manual"].reason_automatic
    assert found[f"{tag}-stock"].supply_type == MTS
    assert found[f"{tag}-mto"].supply_type == MTO
    assert (await repository.made_to_stock()) >= {("003", stock), ("003", out)}
    page, total = await repository.page(
        LineFilters(since=MAY, until=date(2001, 5, 31), supply_type=MTS, q=tag),
        "date",
        False,
        1,
        50,
    )
    assert {row.line.line_key for row in page} == {f"{tag}-out", f"{tag}-stock"}
    rows = await repository.export_rows(LineFilters(since=MAY, until=TODAY, q=tag), 10)
    assert {row[-1] for row in rows} == {MTS, MTO}
