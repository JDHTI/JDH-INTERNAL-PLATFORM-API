"""The copy of Ventas y márgenes against PostgreSQL: the month replaced whole, the filters by
warehouse segment, product and channel, the periods and the breakdowns.

Runs with ``COSTS_TEST_DATABASE_URL`` (never the shared database). The sales are of March 2001 and
the warehouses and the product are tagged, so the test only ever sees and removes its own rows.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert

from app.infrastructure.database import Database
from app.modules.commercial_masters.infrastructure.models import ProductModel
from app.modules.sales.domain.entities import DailySale, SalesFilters
from app.modules.sales.infrastructure.models import (
    SalesDailyLoadModel,
    SalesDailyModel,
    SalesWarehouseModel,
)
from app.modules.sales.infrastructure.repository import SqlAlchemySalesRepository

pytestmark = pytest.mark.skipif(
    not os.getenv("COSTS_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

MARCH = date(2001, 3, 1)
NOW = datetime(2026, 12, 7, tzinfo=UTC)


def _sale(tag, day, warehouse, product, channel, sales, cost, discount=False) -> DailySale:
    return DailySale(
        date(2001, 3, day),
        "001",
        f"{warehouse}{tag}",
        f"{product}{tag}",
        channel,
        discount,
        Decimal(sales),
        Decimal(cost),
        Decimal(2),
        1,
    )


@pytest.fixture
async def world():
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    tag = uuid4().hex[:8]
    async with database.session_factory() as session, session.begin():
        await session.execute(
            insert(SalesWarehouseModel),
            [
                {"code": f"BP{tag}", "name": "PRINCIPAL", "co": "001", "segment": "bp"},
                {"code": f"PR{tag}", "name": "PROMOCIONES", "co": "001", "segment": "promocional"},
            ],
        )
        await session.execute(
            insert(ProductModel),
            [
                {
                    "id": uuid4(),
                    "producto_key": f"A{tag}",
                    "sku": f"SKU{tag}",
                    "description": "Aceite",
                    "is_active": True,
                    "category": f"ALIMENTOS{tag}",
                    "commercial_supplier_code": f"P{tag}",
                    "synced_at": NOW,
                }
            ],
        )
    yield database, tag
    async with database.session_factory() as session, session.begin():
        await session.execute(
            delete(SalesDailyModel).where(SalesDailyModel.day.between(MARCH, date(2001, 3, 31)))
        )
        await session.execute(delete(SalesDailyLoadModel).where(SalesDailyLoadModel.month == MARCH))
        await session.execute(
            delete(SalesWarehouseModel).where(SalesWarehouseModel.code.like(f"%{tag}"))
        )
        await session.execute(delete(ProductModel).where(ProductModel.producto_key == f"A{tag}"))
    await database.engine.dispose()


async def test_a_month_replaced_and_read_by_period_and_breakdown(world) -> None:
    database, tag = world
    repository = SqlAlchemySalesRepository(database)
    rows = [
        _sale(tag, 2, "BP", "A", "RESTAURANTES", "100", "80"),
        _sale(tag, 2, "PR", "A", "RESTAURANTES", "50", "45"),
        _sale(tag, 15, "BP", "B", "", "30", "20"),
        _sale(tag, 15, "BP", "NC", "RESTAURANTES", "-10", "0", discount=True),
    ]

    await repository.replace_month(MARCH, [_sale(tag, 1, "BP", "A", "X", "999", "1")], NOW)
    load = await repository.replace_month(MARCH, rows, NOW)
    month = SalesFilters(since=MARCH, until=date(2001, 3, 31))

    assert (load.rows, load.sales, load.cost) == (4, Decimal(180), Decimal(145))
    totals = await repository.totals(month)
    assert (totals.sales, totals.cost, totals.lines) == (Decimal(180), Decimal(145), 3)
    with_discounts = await repository.totals(
        SalesFilters(since=MARCH, until=date(2001, 3, 31), include_discounts=True)
    )
    assert with_discounts.sales == Decimal(170)
    days = await repository.periods(month, "dia")
    assert [(row.period, row.totals.sales) for row in days] == [
        ("2001-03-02", Decimal(150)),
        ("2001-03-15", Decimal(30)),
    ]
    assert [row.period for row in await repository.periods(month, "mes")] == ["2001-03"]
    bp = await repository.totals(
        SalesFilters(since=MARCH, until=date(2001, 3, 31), segments=("bp",))
    )
    single = await repository.totals(
        SalesFilters(since=MARCH, until=date(2001, 3, 31), warehouses=(f"PR{tag}",))
    )
    assert (bp.sales, single.sales) == (Decimal(130), Decimal(50))
    category = await repository.totals(
        SalesFilters(since=MARCH, until=date(2001, 3, 31), category=f"ALIMENTOS{tag}")
    )
    channel = await repository.totals(
        SalesFilters(since=MARCH, until=date(2001, 3, 31), channel="RESTAURANTES")
    )
    assert (category.sales, channel.sales) == (Decimal(150), Decimal(150))

    warehouses, count = await repository.groups(month, "bodega", "sales", True, 10, 0)
    assert count == 2
    assert [(row.key, row.name, row.segment, row.totals.sales) for row in warehouses] == [
        (f"BP{tag}", "PRINCIPAL", "bp", Decimal(130)),
        (f"PR{tag}", "PROMOCIONES", "promocional", Decimal(50)),
    ]
    references, _ = await repository.groups(month, "referencia", "margin_pct", False, 10, 0)
    assert [(row.key, row.name) for row in references] == [
        (f"SKU{tag}", "Aceite"),
        (None, None),  # the reference not in the products master
    ]
    channels, _ = await repository.groups(month, "canal", "sales", True, 10, 0)
    assert [(row.key, row.totals.sales) for row in channels] == [
        ("RESTAURANTES", Decimal(150)),
        (None, Decimal(30)),
    ]
    loads = [item for item in await repository.loads() if item.month == MARCH]
    assert loads[0].rows == 4
