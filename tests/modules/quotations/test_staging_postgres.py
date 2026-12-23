"""Opt-in: the load of every list pending at once, on PostgreSQL (2026-12-14).

Runs with ``SUPPORT_REQUEST_TEST_DATABASE_URL`` (a scratch database at the head revision).
Two main lists are built and validated with the real service and repository; one load per
list is stored in one transaction, all or none.
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.quotations.application.service import LineChange
from app.modules.quotations.domain.entities import PriceListInfo
from app.modules.quotations.infrastructure.repository import SqlAlchemyQuotationRepository
from tests.modules.quotations.conftest import MAIN_APPROVER, MAIN_MANAGER
from tests.modules.supplier_supports.conftest import TODAY, person

pytestmark = pytest.mark.skipif(
    not os.getenv("SUPPORT_REQUEST_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)


@pytest.fixture
async def database():
    found = Database(os.environ["SUPPORT_REQUEST_TEST_DATABASE_URL"])
    try:
        yield found
    finally:
        await found.dispose()


@pytest.fixture
def repository(database):
    return SqlAlchemyQuotationRepository(database)


async def test_the_loads_of_every_list_are_stored_all_or_none(
    service, review, warehouse, repository, database
) -> None:
    warehouse.lists["002"] = PriceListInfo("002", "GENERAL OCCIDENTE", True, 1)
    warehouse.list_branch_rows["002"] = list(warehouse.list_branch_rows["001"])
    warehouse.list_item_rows["002"] = list(warehouse.list_item_rows["001"])
    manager, analyst = person(MAIN_MANAGER), person(MAIN_APPROVER)
    created = []
    try:
        ids = []
        for code, price in (("001", 4700), ("002", 4800)):
            detail = await service.create_list_update(manager, price_list_id=code, kind="principal")
            created.append(detail.quotation.id)
            priced, _ = await service.update_lines(
                manager,
                detail.quotation.id,
                detail.quotation.version,
                [LineChange("2537", Decimal(price))],
            )
            validated, _ = await review.mark(
                analyst, priced.quotation.id, priced.quotation.version, ["2537"], "validada"
            )
            ids.append(validated.lines[0].id)
        activation = TODAY + timedelta(days=1)
        loads = [
            (review._load(analyst, "principal", [item], activation), [item.line.id])
            for item in await repository.staged("principal")
            if item.quotation_id in created
        ]
        assert [load.price_list_id for load, _ in loads] == ["001", "002"]

        # One item that left the staging refuses them all: nothing of 001 is loaded.
        stale = [loads[0], (loads[1][0], [*loads[1][1], ids[0]])]
        with pytest.raises(ConflictError):
            await repository.create_loads(stale)
        assert sorted(
            item.price_list_id
            for item in await repository.staged("principal")
            if item.quotation_id in created
        ) == ["001", "002"]

        stored = await repository.create_loads(loads)

        assert [load.price_list_id for load in stored] == ["001", "002"]
        assert [
            item for item in await repository.staged("principal") if item.quotation_id in created
        ] == []
        found = {load.id for load in await repository.loads("principal", 100)}
        assert {load.id for load, _ in loads} <= found
    finally:
        for quotation_id in created:
            await repository.delete(quotation_id)
        async with database.session_factory() as session, session.begin():
            await session.execute(
                text("delete from price_list_loads where created_by = :who"),
                {"who": analyst.email},
            )


async def test_several_headers_are_written_all_or_none(service, warehouse, repository) -> None:
    """«Por cargar» marks the updates of one file together (2026-12-23)."""

    warehouse.lists["002"] = PriceListInfo("002", "GENERAL OCCIDENTE", True, 1)
    warehouse.list_branch_rows["002"] = list(warehouse.list_branch_rows["001"])
    warehouse.list_item_rows["002"] = list(warehouse.list_item_rows["001"])
    manager = person(MAIN_MANAGER)
    created = []
    try:
        for code in ("001", "002"):
            detail = await service.create_list_update(manager, price_list_id=code, kind="principal")
            created.append(detail.quotation)
        first, second = created
        marked = [
            replace(item, review_note="cargada", version=item.version + 1) for item in created
        ]

        with pytest.raises(ConflictError):
            await repository.write_headers(
                [(marked[0], first.version), (marked[1], second.version + 5)]
            )
        assert (await repository.get(first.id)).quotation.version == first.version

        await repository.write_headers([(marked[0], first.version), (marked[1], second.version)])

        for item in created:
            stored = await repository.get(item.id)
            assert stored.quotation.version == item.version + 1
            assert stored.quotation.review_note == "cargada" and stored.lines
            # Only the headers: what the bulk mark reads.
            assert (await repository.get_lines(item.id, ())).lines == ()
    finally:
        for item in created:
            await repository.delete(item.id)
