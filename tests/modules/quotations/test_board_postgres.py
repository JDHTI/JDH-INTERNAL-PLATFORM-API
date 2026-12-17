"""Opt-in: the trend, «sin precio» and «no aplicada» filters of the board on PostgreSQL.

Runs with ``SUPPORT_REQUEST_TEST_DATABASE_URL`` (a scratch database at the head revision).
A main list is built with the real service and repository, then read with the board's SQL.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.infrastructure.database import Database
from app.modules.quotations.application.service import LineChange
from app.modules.quotations.domain.board import BoardFilter
from app.modules.quotations.domain.entities import ItemInfo, ListItem, ListPrice, StockRow
from app.modules.quotations.infrastructure.board_repository import SqlAlchemyBoardRepository
from app.modules.quotations.infrastructure.repository import SqlAlchemyQuotationRepository
from tests.modules.quotations.conftest import MAIN_MANAGER, cost, product
from tests.modules.supplier_supports.conftest import person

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
    # The quotation service of the conftest writes to the scratch database.
    return SqlAlchemyQuotationRepository(database)


def _item(sku: str, price: str | None) -> ListItem:
    info = ItemInfo(sku, f"Item {sku}", "UNID", Decimal(19), "359")
    if price is None:
        return ListItem(info, None, placeholder=True)
    return ListItem(info, Decimal(price))


async def test_the_trend_and_the_rows_without_a_list_price(
    service, warehouse, masters, database, repository
) -> None:
    for sku in ("90001", "90002", "90003"):
        masters.catalog[sku] = product(sku)
        warehouse.cost_rows[sku] = cost(sku, inventory="3000")
    # The list's current prices; 90003 keeps only a placeholder.
    warehouse.prices["90001"] = ListPrice("90001", Decimal(4568))
    warehouse.prices["90002"] = ListPrice("90002", Decimal(4568))
    warehouse.prices["90003"] = ListPrice("90003", Decimal(1))
    warehouse.list_item_rows["001"] = [
        _item("2537", "4568"),  # new price above: sube
        _item("90001", "4568"),  # on the minimum: estable
        _item("90002", "4568"),  # over the target: baja
        _item("90003", None),  # placeholder: sin precio
    ]
    # In stock in 001's warehouse and not on the list: pending to assign (2026-12-02).
    masters.catalog["90004"] = product("90004")
    warehouse.cost_rows["90004"] = cost("90004", inventory="3000")
    warehouse.item_rows["90004"] = ItemInfo("90004", "Item 90004", "UNID", Decimal(19), "359")
    warehouse.stocked = {"90004": ("MDE1",)}
    manager = person(MAIN_MANAGER)
    detail = await service.create_list_update(manager, price_list_id="001", kind="principal")
    quotation_id = detail.quotation.id
    load_id = uuid4()
    try:
        await service.update_lines(
            manager,
            quotation_id,
            1,
            [LineChange("2537", Decimal(5000)), LineChange("90001", Decimal(4000))],
        )
        board = SqlAlchemyBoardRepository(database)

        async def skus(**values) -> tuple[list[str], dict[str, int]]:
            rows, total, counts = await board.rows([quotation_id], BoardFilter(**values), 1, 50)
            assert total == len(rows)
            return sorted(row.line.sku for row in rows), counts

        # In stock, as the sync stores it (the board leaves out what has none).
        await board.set_stock(
            quotation_id,
            {sku: (Decimal(5), Decimal(5)) for sku in ("2537", "90001", "90002", "90003", "90004")},
        )
        # The rule of 2026-11-26: cost 820 at an 18 % minimum margin is a minimum price of 1000;
        # a current price under it goes up (the new price does not decide). 2026-12-09: at or
        # over it, «baja» only over the target (20 % + half a point), else «estable». 2026-12-11:
        # each needs a change of at least 1 % of the current price (the optimal is 1025).
        async with database.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "update quotation_lines set cost = 820, min_margin_pct = 0.18,"
                    " target_margin_pct = 0.20, min_price = 1000, optimal_price = 1025,"
                    " last_price = case sku when '2537' then 900"
                    " when '90001' then 1000 when '90002' then 1500 else last_price end,"
                    " current_margin_with_support_pct = case sku when '2537' then 0.0889"
                    " when '90001' then 0.18 when '90002' then 0.4533"
                    " else current_margin_with_support_pct end"
                    " where quotation_id = :id"
                ),
                {"id": quotation_id},
            )
        assert (await skus())[0] == ["2537", "90001", "90002", "90003", "90004"]
        assert (await skus(trend="sube"))[0] == ["2537"]
        assert (await skus(trend="baja"))[0] == ["90002"]
        assert (await skus(trend="estable"))[0] == ["90001"]
        assert (await skus(chip="alza"))[0] == ["2537"]

        # 2026-12-02: the floor is the minimum price, net of the supplier's support. With a
        # support that leaves it at 890, 900 covers it, though cost / (1 − 18 %) is 1000.
        async def minimum(value: int) -> None:
            async with database.session_factory() as session, session.begin():
                await session.execute(
                    text(
                        "update quotation_lines set min_price = :value"
                        " where quotation_id = :id and sku = '2537'"
                    ),
                    {"id": quotation_id, "value": value},
                )

        await minimum(890)
        assert (await skus(trend="sube"))[0] == []
        assert (await skus(trend="baja"))[0] == ["90002"]
        assert (await skus(trend="estable"))[0] == ["2537", "90001"]
        await minimum(1000)
        found, counts = await skus(without_list_price=True)
        assert found == ["90003"]
        # The trends and «sin precio» are one group: counted without any of them.
        assert {name: counts[name] for name in ("sube", "baja", "estable", "sin_precio")} == {
            "sube": 1,
            "baja": 1,
            "estable": 1,
            "sin_precio": 1,
        }
        assert counts["todos"] == 1  # «sin precio» is on: only that row
        # «Por asignar» is in the same group: the added line, never «sin precio».
        assert counts["por_asignar"] == 1
        found, counts = await skus(not_listed=True)
        assert found == ["90004"] and counts["todos"] == 1 and counts["sin_precio"] == 1
        assert [
            key.sku for key in await board.keys([quotation_id], BoardFilter(not_listed=True))
        ] == ["90004"]
        assert (await board.list_counts([quotation_id]))[quotation_id]["por_asignar"] == 1
        # Combined with a chip: under «validada» (none) every trend counts 0; under
        # «sin_marcar» (all four) each counts its rows.
        _, counts = await skus(chip="validada")
        assert (counts["sube"], counts["baja"], counts["estable"], counts["sin_precio"]) == (
            0,
            0,
            0,
            0,
        )
        _, counts = await skus(chip="sin_marcar", trend="sube")
        assert (counts["sube"], counts["baja"], counts["estable"]) == (1, 1, 1)
        assert counts["sin_marcar"] == 1  # the chip's count follows the trend
        assert (await skus(chip="sin_marcar", trend="baja"))[0] == ["90002"]
        keys = await board.keys([quotation_id], BoardFilter(trend="sube"))
        assert [key.sku for key in keys] == ["2537"]
        # The threshold (2026-12-11): 995 under a minimum of 1000 (0,5 %) and 1500 over an
        # optimal of 1495 (0,3 %) are «estable» at 1 %; at 0 they go up and down again.
        async with database.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "update quotation_lines set"
                    " last_price = case sku when '2537' then 995 else last_price end,"
                    " optimal_price = case sku when '90002' then 1495 else optimal_price end"
                    " where quotation_id = :id"
                ),
                {"id": quotation_id},
            )
        found, counts = await skus(trend="estable")
        assert found == ["2537", "90001", "90002"]
        assert (counts["sube"], counts["baja"], counts["estable"]) == (0, 0, 3)
        assert (await skus(chip="alza"))[0] == []
        assert (await skus(trend="sube", variation=Decimal(0)))[0] == ["2537"]
        assert (await skus(trend="baja", variation=Decimal(0)))[0] == ["90002"]
        assert (await skus(trend="estable", variation=Decimal(0)))[0] == ["90001"]
        # 2026-12-14: a new price less than 1 % from the current one, either way, is
        # «bajo_umbral»: 90001 at 1005 over 1000 (0,5 %) and 90002 at 1490 under 1500. 2537
        # moves from 995 to 5000; 90003 has no new price.
        async with database.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "update quotation_lines set new_price = case sku when '90001' then 1005"
                    " when '90002' then 1490 else new_price end where quotation_id = :id"
                ),
                {"id": quotation_id},
            )
        found, counts = await skus(chip="bajo_umbral")
        assert found == ["90001", "90002"] and counts["bajo_umbral"] == 2
        # At 0,6 % only the 0,5 % change stays (1490 is 0,67 % under 1500).
        assert (await skus(chip="bajo_umbral", variation=Decimal("0.006")))[0] == ["90001"]
        # Chained filters (2026-12-11): each facet's count is the rows /main/rows shows with
        # it, and «todos menos» leaves exactly those out.
        suppliers, categories = await board.facets([quotation_id], BoardFilter())
        assert suppliers and all(count > 0 for _, count in (*suppliers, *categories))
        _, every = await skus()
        for value, count in suppliers:
            assert len((await skus(suppliers=(value,)))[0]) == count
            assert len((await skus(exclude_suppliers=(value,)))[0]) == every["todos"] - count
        for value, count in categories:
            assert len((await skus(categories=(value,)))[0]) == count
        first = suppliers[0][0]
        # The supplier facet ignores the supplier filters; the category one follows them.
        assert (await board.facets([quotation_id], BoardFilter(suppliers=(first,))))[0] == suppliers
        # «Con existencia» (on by default) leaves out what the sync read at 0; off, it shows.
        await board.set_stock(quotation_id, {"2537": (Decimal(5), Decimal(5))})
        assert (await skus())[0] == ["2537"]
        found, counts = await skus(in_stock=False)
        assert found == ["2537", "90001", "90002", "90003", "90004"] and counts["todos"] == 5

        # By warehouse (2026-11-26): the breakdown is stored with the totals; the filter
        # keeps the rows in stock in a chosen warehouse and sorts by their stock there.
        await board.set_stock(
            quotation_id,
            {"2537": (Decimal(8), Decimal(8)), "90001": (Decimal(5), None)},
            [
                StockRow("2537", "MDE1", "MEDELLIN", "001", Decimal(2), Decimal(2)),
                StockRow("2537", "MDE3", "CUARTO FRIO", "001", Decimal(6), Decimal(6)),
                StockRow("90001", "MDE1", "MEDELLIN", "001", Decimal(5), None),
            ],
        )
        assert (await skus(warehouses=("MDE3",)))[0] == ["2537"]
        rows, _, _ = await board.rows(
            [quotation_id],
            BoardFilter(warehouses=("MDE1",), sort="existencia", descending=True),
            1,
            50,
        )
        assert [row.line.sku for row in rows] == ["90001", "2537"]
        breakdown = {row.line.sku: row.stock_by_warehouse for row in rows}
        assert [item.warehouse for item in breakdown["2537"]] == ["MDE3", "MDE1"]
        # A warehouse of no list of the board's updates leaves nothing.
        assert (await skus(warehouses=("BAQ1",)))[0] == []

        # 2026-12-17: 2537 loaded at 5000 while SIESA still has 995 is «no_aplicada» once the
        # list was synced after the load and on or after its activation date (Bogotá).
        def utc(day: int, hour: int) -> datetime:
            return datetime(2026, 12, day, hour, tzinfo=UTC)

        async def loaded(created: datetime, built: datetime) -> None:
            async with database.session_factory() as session, session.begin():
                await session.execute(
                    text("update price_list_loads set created_at = :created where id = :load"),
                    {"load": load_id, "created": created},
                )
                await session.execute(
                    text("update quotations set built_at = :built where id = :id"),
                    {"id": quotation_id, "built": built},
                )

        async with database.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "insert into price_list_loads (id, kind, price_list_id, activation_date,"
                    " line_count, rows, created_by, created_at) values (:load, 'principal',"
                    " '001', date '2026-12-16', 1, '[]', 'prueba@jdh.com.co', now())"
                ),
                {"load": load_id},
            )
            await session.execute(
                text(
                    "update quotation_lines set load_id = :load, review_status = 'validada'"
                    " where quotation_id = :id and sku = '2537'"
                ),
                {"id": quotation_id, "load": load_id},
            )
        # Marked 2026-12-15 14:19 Bogotá, synced 2026-12-16 06:00 Bogotá.
        await loaded(utc(15, 19), utc(16, 11))
        found, counts = await skus(chip="no_aplicada")
        assert found == ["2537"] and counts["no_aplicada"] == 1
        rows, _, _ = await board.rows([quotation_id], BoardFilter(), 1, 50)
        assert [row.line.sku for row in rows if row.not_applied] == ["2537"]
        assert (await board.list_counts([quotation_id]))[quotation_id]["no_aplicada"] == 1
        # Synced on 2026-12-15 at 23:00 Bogotá (04:00 UTC on the 16th): before the activation.
        await loaded(utc(15, 19), utc(16, 4))
        assert (await skus(chip="no_aplicada"))[0] == []
        # Synced before the load was marked.
        await loaded(utc(16, 12), utc(16, 11))
        assert (await skus(chip="no_aplicada"))[0] == []
    finally:
        await repository.delete(quotation_id)
        async with database.session_factory() as session, session.begin():
            await session.execute(
                text("delete from price_list_loads where id = :load"), {"load": load_id}
            )
