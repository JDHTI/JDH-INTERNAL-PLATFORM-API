"""The board of Listas principales: every main list in one table."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError
from app.modules.jobs.domain.entities import JobRun
from app.modules.jobs.domain.registry import OPEN_STATUSES, RunStatus
from app.modules.quotations.application.main_board import MainBoardService, PriceInput
from app.modules.quotations.domain.board import (
    BOGOTA,
    BoardFilter,
    BoardKey,
    BoardRow,
    IncreaseInfo,
    WarehouseStock,
    not_applied,
)
from app.modules.quotations.domain.entities import (
    ItemInfo,
    ListItem,
    PriceListInfo,
    PriceListLoad,
    StockRow,
)
from app.modules.quotations.domain.pricing import MAIN_LIST_WAREHOUSES
from app.modules.quotations.domain.vocabulary import MAIN_LIST
from tests.modules.quotations.conftest import MAIN_APPROVER, MAIN_MANAGER, NIT, branch
from tests.modules.supplier_supports.conftest import person

TOLERANCE = Decimal("0.005")


def _floor(line) -> Decimal | None:
    """The row's minimum price: the highest cost at the minimum margin net of the support
    (BI, 2026-12-02)."""

    return line.min_price


def _trend(line, trend: str) -> bool:
    """As the board's SQL: under the floor goes up; at or over it, an old dearer lot is
    «transicion» (2026-12-04), a margin more than half a point over the target «baja» and the
    rest «estable» (2026-12-09); without a current price or a minimum price, no trend."""

    floor = _floor(line)
    if line.last_price is None or floor is None:
        return False
    if trend == "sube":
        return line.last_price < floor
    if line.last_price < floor:
        return False
    if trend == "transicion":
        return line.cost_transition
    if line.cost_transition:
        return False
    margin, target = line.current_margin_with_support_pct, line.target_margin_pct
    over = margin is not None and target is not None and margin > target + TOLERANCE
    return over if trend == "baja" else not over


def _chip(line, chip: str) -> bool:
    margin, target = line.current_margin_with_support_pct, line.target_margin_pct
    judged = line.last_price is not None and margin is not None and target is not None
    up = _trend(line, "sube")
    return {
        "sin_marcar": line.review_status == "sin_marcar" and line.load_id is None,
        "por_validar": line.review_status == "por_validar" and line.load_id is None,
        "validada": line.review_status == "validada" and line.load_id is None,
        "cargada": line.load_id is not None,
        "alza": up,
        "objetivo": judged and not up and margin <= target + TOLERANCE,
        "encima": judged and not up and margin > target + TOLERANCE,
        "alerta": line.is_active
        and (line.below_target or line.cost is None or "precio_marcador" in line.problems),
        # 2026-12-14: a new price, not loaded, less than 1 % away from the current one.
        "bajo_umbral": line.load_id is None
        and line.new_price is not None
        and line.last_price is not None
        and line.last_price > 0
        and abs(line.new_price - line.last_price) < line.last_price * Decimal("0.01"),
    }[chip]


class FakeBoardRepository:
    """The board's reads over the in-memory quotations."""

    def __init__(self, quotations) -> None:
        self.quotations = quotations
        # What the sync stored: (on hand, available) by (update, SKU), and the stock by
        # warehouse (2026-11-26).
        self.stock: dict[tuple, tuple] = {}
        self.breakdown: dict[tuple, tuple[WarehouseStock, ...]] = {}

    async def set_stock(self, quotation_id, stock, breakdown=()):
        for key in [key for key in self.breakdown if key[0] == quotation_id]:
            del self.breakdown[key]
        for row in breakdown:
            if row.on_hand > 0:
                self.breakdown[(quotation_id, row.sku)] = (
                    *self.breakdown.get((quotation_id, row.sku), ()),
                    WarehouseStock(row.warehouse, row.warehouse_name, row.on_hand, row.available),
                )
        for line in self.quotations.items[quotation_id].lines:
            if not line.is_local:
                self.stock[(quotation_id, line.sku)] = stock.get(line.sku, (Decimal(0), Decimal(0)))

    async def current_updates(self, kind):
        latest = {}
        for detail in self.quotations.items.values():
            quotation = detail.quotation
            if quotation.kind != kind:
                continue
            seen = latest.get(quotation.price_list_id)
            if seen is None or quotation.created_at > seen.created_at:
                latest[quotation.price_list_id] = quotation
        return [latest[code] for code in sorted(latest)]

    def _matching(self, ids, board: BoardFilter, with_chip=True):
        for quotation_id in ids:
            detail = self.quotations.items[quotation_id]
            quotation = detail.quotation
            if board.lists and quotation.price_list_id not in board.lists:
                continue
            chosen = set(board.warehouses)
            own = set(MAIN_LIST_WAREHOUSES.get(quotation.price_list_id, ()))
            if chosen and not chosen & own:
                continue
            for line in detail.lines:
                if board.q and not (
                    line.sku.startswith(board.q)
                    or board.q.lower() in (line.description or "").lower()
                ):
                    continue
                stale = self._not_applied(line, quotation)
                if with_chip and board.chip == "no_aplicada":
                    if not stale:
                        continue
                elif with_chip and board.chip and not _chip(line, board.chip):
                    continue
                if board.trend and not _trend(line, board.trend):
                    continue
                if board.without_list_price and (
                    line.last_price is not None or line.origin == "agregado"
                ):
                    continue
                if board.not_listed and line.origin != "agregado":
                    continue
                on_hand, available = self.stock.get((quotation.id, line.sku), (None, None))
                by_warehouse = self.breakdown.get((quotation.id, line.sku), ())
                if chosen and board.in_stock:
                    if not any(item.warehouse in chosen for item in by_warehouse):
                        continue  # in stock in a warehouse chosen (2026-11-26)
                elif board.in_stock and on_hand is not None and on_hand <= 0:
                    continue  # only what is in stock (2026-11-23)
                yield BoardRow(
                    quotation.id,
                    quotation.version,
                    quotation.price_list_id,
                    quotation.price_list_name,
                    line,
                    on_hand,
                    available,
                    by_warehouse,
                    not_applied=stale,
                )

    def _not_applied(self, line, quotation) -> bool:
        """As the board's SQL: the row's load, read from the loads made."""

        load = next((item for item in self.quotations.loads_made if item.id == line.load_id), None)
        return not_applied(line, load, quotation.built_at)

    async def rows(self, ids, board, page, size):
        rows = list(self._matching(ids, board))
        if board.sort == "existencia":
            # Most stock first, unread last (as NULLS LAST does).
            rows.sort(key=lambda row: (row.stock_on_hand is None, -(row.stock_on_hand or 0)))
        everything = list(self._matching(ids, board, with_chip=False))
        counts = {
            chip: sum(1 for row in everything if _chip(row.line, chip))
            for chip in (
                "sin_marcar",
                "por_validar",
                "validada",
                "cargada",
                "alza",
                "objetivo",
                "encima",
                "alerta",
                "bajo_umbral",
            )
        }
        counts["no_aplicada"] = sum(1 for row in everything if row.not_applied)
        counts["todos"] = len(everything)
        return rows[(page - 1) * size : page * size], len(rows), counts

    async def keys(self, ids, board):
        return [BoardKey(row.quotation_id, row.line.sku) for row in self._matching(ids, board)]

    async def facets(self, ids, board):
        self.facet_filters = [*getattr(self, "facet_filters", []), board]
        suppliers: dict[str, int] = {}
        categories: dict[str, int] = {}
        for row in self._matching(ids, board):
            if row.line.supplier_name:
                suppliers[row.line.supplier_name] = suppliers.get(row.line.supplier_name, 0) + 1
            if row.line.category:
                categories[row.line.category] = categories.get(row.line.category, 0) + 1
        return sorted(suppliers.items()), sorted(categories.items())

    async def list_counts(self, ids):
        result = {}
        for quotation_id in ids:
            counts = {}
            for line in self.quotations.items[quotation_id].lines:
                state = "cargada" if line.load_id else line.review_status
                counts[state] = counts.get(state, 0) + 1
                if line.origin == "agregado":
                    counts["por_asignar"] = counts.get("por_asignar", 0) + 1
            result[quotation_id] = counts
        return result

    async def options(self, ids):
        lines = [line for item in ids for line in self.quotations.items[item].lines]
        return (
            sorted({line.supplier_name for line in lines if line.supplier_name}),
            sorted({line.category for line in lines if line.category}),
        )


@pytest.fixture
def board(service, review, repository, insights, warehouse) -> MainBoardService:
    # A second main list, 002, with the same abrasive at another price and a liquor.
    warehouse.lists["002"] = PriceListInfo("002", "GENERAL OCCIDENTE", True, 1)
    warehouse.list_branch_rows["002"] = [
        branch(price_list_id="002", billing_center_code="002", nit=NIT, customer_key="k-002")
    ]
    warehouse.list_item_rows["002"] = [
        ListItem(ItemInfo("2537", "Abrasivo", "UNID", Decimal(19), "359"), Decimal("3100")),
        ListItem(
            ItemInfo("26278", "Ginebra Selva x700ml", "UNID", Decimal(5), "359"), Decimal(90000)
        ),
    ]
    # Both are in stock in Occidente (the board only shows what is in stock, 2026-11-23).
    insights.stock_rows += [
        StockRow("2537", "OCC1", "PEREIRA PRINCIPAL", "002", Decimal(30), Decimal(30)),
        StockRow("26278", "OCC1", "PEREIRA PRINCIPAL", "002", Decimal(12), Decimal(10)),
    ]
    return MainBoardService(
        quotations=service,
        review=review,
        repository=FakeBoardRepository(repository),
        insights=insights,
    )


@pytest.fixture
def collaborator():
    return person(MAIN_MANAGER)


@pytest.fixture
def analyst():
    return person(MAIN_APPROVER)


async def test_the_board_reads_the_variation_threshold_of_the_settings(board, collaborator) -> None:
    """2026-12-11: «sube» and «baja» need the threshold of the Ajuste de criterios (1 % by
    default); the overview says it and every read of rows or keys carries it."""

    assert (await board.overview(collaborator)).variation == Decimal("0.01")

    class Settings:
        async def list_variation(self) -> Decimal:
            return Decimal("0.02")

    board.variation = Settings()
    seen: list[Decimal] = []
    rows, keys = board.repository.rows, board.repository.keys

    async def read_rows(ids, filters, page, size):
        seen.append(filters.variation)
        return await rows(ids, filters, page, size)

    async def read_keys(ids, filters):
        seen.append(filters.variation)
        return await keys(ids, filters)

    board.repository.rows, board.repository.keys = read_rows, read_keys

    assert (await board.overview(collaborator)).variation == Decimal("0.02")
    await board.rows(collaborator, BoardFilter(trend="sube"), 1, 50)
    await board.keys(collaborator, BoardFilter(trend="baja"))
    assert seen == [Decimal("0.02"), Decimal("0.02")]


async def test_the_facets_count_the_rows_of_the_filter(board, collaborator) -> None:
    """Chained filters (2026-12-11): the suppliers and categories of the filter's rows, with
    the exclusions and the threshold passed to the repository."""

    await board.build(collaborator, "002")
    found = await board.facets(
        collaborator, BoardFilter(lists=("002",), exclude_suppliers=("OTRO",))
    )

    assert sum(item.count for item in found.suppliers) >= 1
    assert all(item.count > 0 for item in (*found.suppliers, *found.categories))
    seen = board.repository.facet_filters[-1]
    assert seen.exclude_suppliers == ("OTRO",) and seen.variation == Decimal("0.01")
    with pytest.raises(ForbiddenError):
        await board.facets(person("otro@jdh.com.co"), BoardFilter())


async def test_every_main_list_is_on_the_board_and_built_one_by_one(board, collaborator) -> None:
    before = await board.overview(collaborator)

    assert [item.code for item in before.lists][:3] == ["1", "001", "002"]
    assert all(item.quotation_id is None for item in before.lists)

    built = await board.build(collaborator, "001")
    await board.build(collaborator, "002")
    after = await board.overview(collaborator)

    assert built.quotation_id is not None and built.line_count == 1
    by_code = {item.code: item for item in after.lists}
    assert by_code["002"].line_count == 2 and by_code["002"].counts == {"sin_marcar": 2}
    assert by_code["003"].quotation_id is None
    with pytest.raises(InvalidInputError, match="no es una lista principal"):
        await board.build(collaborator, "10U")
    # Building again refreshes the same update, it does not open a second one.
    again = await board.build(collaborator, "001")
    assert again.quotation_id == built.quotation_id


async def test_the_board_reads_every_list_in_one_table_and_filters_by_list(
    board, collaborator
) -> None:
    await board.build(collaborator, "001")
    await board.build(collaborator, "002")

    everything = await board.rows(collaborator, BoardFilter(), 1, 50)
    only = await board.rows(collaborator, BoardFilter(lists=("002",)), 1, 50)

    assert [(row.price_list_id, row.line.sku) for row in everything.page.rows] == [
        ("001", "2537"),
        ("002", "2537"),
        ("002", "26278"),
    ]
    assert everything.page.counts["sin_marcar"] == 3
    assert [row.line.sku for row in only.page.rows] == ["2537", "26278"]
    with pytest.raises(InvalidInputError):
        await board.rows(collaborator, BoardFilter(lists=("10U",)), 1, 50)
    with pytest.raises(ForbiddenError):
        await board.rows(person("otro@jdh.com.co"), BoardFilter(), 1, 50)


async def test_prices_reviews_and_notes_reach_each_list(
    board, repository, collaborator, analyst
) -> None:
    await board.build(collaborator, "001")
    await board.build(collaborator, "002")
    rows = (await board.rows(collaborator, BoardFilter(), 1, 50)).page.rows
    keys = [BoardKey(row.quotation_id, row.line.sku) for row in rows]
    full_reads = repository.full_reads

    priced = await board.set_prices(
        collaborator,
        [
            PriceInput(keys[0].quotation_id, "2537", Decimal(4700)),
            PriceInput(keys[1].quotation_id, "2537", Decimal(3300)),
        ],
    )
    assert priced.done == 2 and priced.skipped == ()
    # A new price is validated at once (2026-12-02); the answer has the rows as they are now.
    assert [
        (row.price_list_id, row.line.new_price, row.line.review_status, row.line.reviewed_by)
        for row in priced.rows
    ] == [
        ("001", Decimal(4700), "validada", MAIN_MANAGER),
        ("002", Decimal(3300), "validada", MAIN_MANAGER),
    ]
    assert priced.rows[1].line.variation_pct is not None
    # Taking a validated item back is still only for who validates.
    with pytest.raises(ForbiddenError):
        await board.mark(collaborator, keys[:2], "sin_marcar")
    unmarked = await board.mark(analyst, keys[:2], "sin_marcar")
    assert unmarked.done == 2 and {row.line.review_status for row in unmarked.rows} == {
        "sin_marcar"
    }
    marked = await board.mark(collaborator, keys, "por_validar")
    # The liquor has no new price: it cannot be marked.
    assert marked.done == 2 and [item.sku for item in marked.skipped] == ["26278"]
    with pytest.raises(ForbiddenError):
        await board.mark(collaborator, keys[:2], "validada")
    validated = await board.mark(analyst, keys[:2], "validada")
    assert validated.done == 2
    noted = await board.note(collaborator, keys[2].quotation_id, "26278", "Revisar el impuesto")
    assert noted.line.note == "Revisar el impuesto"
    # Every edit read and wrote only its rows, never a whole list.
    assert repository.full_reads == full_reads

    after = await board.rows(collaborator, BoardFilter(chip="validada"), 1, 50)
    assert {(row.price_list_id, row.line.new_price) for row in after.page.rows} == {
        ("001", Decimal(4700)),
        ("002", Decimal(3300)),
    }


async def test_the_board_is_shared_by_every_collaborator(board, service, collaborator) -> None:
    await board.build(collaborator, "002")
    service.main_managers.emails.add("otro.colaborador@jdh.com.co")
    other = person("otro.colaborador@jdh.com.co")
    rows = (await board.rows(other, BoardFilter(), 1, 50)).page.rows

    edit = await board.apply(
        other, [BoardKey(row.quotation_id, row.line.sku) for row in rows], "optimo"
    )

    # Another collaborator edits a list someone else built; the liquor has no cost.
    assert edit.done == 1
    assert [(item.sku, item.reason) for item in edit.skipped] == [
        ("26278", "Sin costo: no hay precio sugerido")
    ]
    after = {
        row.line.sku: row.line for row in (await board.rows(other, BoardFilter(), 1, 50)).page.rows
    }
    assert after["2537"].new_price == after["2537"].optimal_price
    cleared = await board.apply(
        other, [BoardKey(row.quotation_id, row.line.sku) for row in rows], "limpiar"
    )
    assert cleared.done == 2


async def test_a_price_moves_the_counts_of_its_list_without_reading_it_whole(
    board, repository, collaborator
) -> None:
    await board.build(collaborator, "002")
    rows = (await board.rows(collaborator, BoardFilter(), 1, 50)).page.rows
    update = rows[0].quotation_id
    before = repository.items[update].quotation

    await board.set_prices(collaborator, [PriceInput(update, "2537", Decimal(3300))])
    priced = repository.items[update].quotation
    cleared = await board.set_prices(collaborator, [PriceInput(update, "2537", None)])
    after = repository.items[update].quotation

    assert priced.changed_count == before.changed_count + 1
    assert priced.version == before.version + 1 and priced.line_count == before.line_count
    # Cleared, the row is unmarked and out of the count again.
    assert cleared.rows[0].line.review_status == "sin_marcar"
    assert cleared.rows[0].line.reviewed_by is None
    assert after.changed_count == before.changed_count


async def test_the_sync_stores_the_stock_and_the_board_sorts_by_it(
    board, insights, collaborator
) -> None:
    await board.build(collaborator, "002")
    await board.build(collaborator, "001")
    insights.calls.clear()

    result = await board.rows(collaborator, BoardFilter(sort="existencia", descending=True), 1, 50)

    first = result.page.rows[0]
    # 2537 has 80 in MDE1 (list 001); list 002's warehouses have 30 and 12.
    assert (first.price_list_id, first.line.sku, first.stock_on_hand) == ("001", "2537", 80)
    assert result.stock[(first.quotation_id, "2537")].on_hand == Decimal(80)
    assert [row.stock_on_hand for row in result.page.rows[1:]] == [30, 12]
    # The page does not read the warehouse: the sync stored the stock of every row.
    assert not [call for call in insights.calls if call[0] == "stock"]

    # A list not synced since the stock is stored is read page by page.
    board.repository.stock.clear()
    again = await board.rows(collaborator, BoardFilter(), 1, 50)
    assert again.stock_read and again.stock[(first.quotation_id, "2537")].on_hand == Decimal(80)
    # One read per list.
    assert [call[0] for call in insights.calls] == ["stock", "stock"]


async def test_the_board_breaks_the_stock_down_by_warehouse_and_filters_by_it(
    board, insights, collaborator
) -> None:
    """2026-11-26: each list reads its own warehouses (BI's mapping), stores the stock of
    each one, and the board filters by warehouse showing only the chosen ones' stock."""

    await board.build(collaborator, "002")
    await board.build(collaborator, "001")
    reads = {tuple(call[2]) for call in insights.calls if call[0] == "stock"}
    assert ("MDE1", "MDE3") in reads and ("OCC1", "OCC16") in reads

    every = await board.rows(collaborator, BoardFilter(), 1, 50)
    row = next(item for item in every.page.rows if item.price_list_id == "002")
    assert {item.warehouse for item in row.stock_by_warehouse} <= {"OCC1", "OCC16"}
    assert row.stock_by_warehouse

    chosen = row.stock_by_warehouse[0]
    only = await board.rows(collaborator, BoardFilter(warehouses=(chosen.warehouse,)), 1, 50)
    assert {item.price_list_id for item in only.page.rows} == {"002"}
    picked = next(item for item in only.page.rows if item.line.sku == row.line.sku)
    assert only.stock[(picked.quotation_id, picked.line.sku)].on_hand == chosen.on_hand

    overview = await board.overview(collaborator)
    # The warehouses of the configured lists, in list order, without repeats.
    assert overview.warehouses[:2] == ("MDE1", "MDE3")
    assert len(overview.warehouses) == len(set(overview.warehouses))
    assert next(item for item in overview.lists if item.code == "001").warehouses == (
        "MDE1",
        "MDE3",
    )
    with pytest.raises(InvalidInputError, match="bodega"):
        await board.rows(collaborator, BoardFilter(warehouses=("XYZ9",)), 1, 50)


async def test_the_trend_filter_is_checked_and_reaches_the_keys(board, collaborator) -> None:
    """``trend`` and ``without_list_price`` filter the rows and the keys; the SQL is checked
    on PostgreSQL in ``test_board_postgres``. «estable» is back since 2026-12-09: on or under
    the target, not «baja»."""

    await board.build(collaborator, "002")
    for unknown in ("arriba", "bajando"):
        with pytest.raises(InvalidInputError, match="Tendencia desconocida"):
            await board.rows(collaborator, BoardFilter(trend=unknown), 1, 50)
    every = await board.keys(collaborator, BoardFilter())
    groups = [
        set(await board.keys(collaborator, BoardFilter(trend=trend)))
        for trend in ("sube", "baja", "estable", "transicion")
    ]
    # The four trends never overlap, and all are rows of the board.
    for index, group in enumerate(groups):
        assert group <= set(every)
        assert not any(group & other for other in groups[index + 1 :])
    unpriced = await board.keys(collaborator, BoardFilter(without_list_price=True))
    assert not set(unpriced) & set().union(*groups)


async def test_the_board_hides_what_is_out_of_stock_and_small_rises(
    board, insights, collaborator
) -> None:
    """2026-11-23: a row the sync read at 0 is not on the board. 2026-11-26: a current price
    under the floor goes up («alza» and «sube»), else down; the floor is the row's minimum
    price since 2026-12-02 (net of the support)."""

    insights.stock_rows = [row for row in insights.stock_rows if row.sku != "26278"]
    await board.build(collaborator, "002")

    result = await board.rows(collaborator, BoardFilter(), 1, 50)

    assert [row.line.sku for row in result.page.rows] == ["2537"]
    assert result.page.counts["todos"] == 1
    line = replace(
        result.page.rows[0].line,
        cost=Decimal("820"),
        min_margin_pct=Decimal("0.18"),
        min_price=Decimal("1000"),
        new_price=None,
        target_margin_pct=Decimal("0.20"),
        current_margin_with_support_pct=Decimal("0.30"),
    )
    # 820 / 0.82 = 1000: the minimum price, the floor.
    assert _chip(replace(line, last_price=Decimal("999")), "alza")
    assert _trend(replace(line, last_price=Decimal("999")), "sube")
    assert _trend(replace(line, last_price=Decimal("1000")), "baja")
    assert not _chip(replace(line, last_price=Decimal("1000")), "alza")
    # 2026-12-09: on the target (or half a point over it) it is «estable», not «baja».
    on_target = replace(
        line, last_price=Decimal("1030"), current_margin_with_support_pct=Decimal("0.205")
    )
    assert _trend(on_target, "estable") and not _trend(on_target, "baja")
    assert _chip(on_target, "objetivo")
    # The new price no longer decides: only the current one against the floor.
    assert _trend(replace(line, last_price=Decimal("999"), new_price=Decimal("2000")), "sube")
    # Without a minimum price (no cost) there is no trend.
    assert not _trend(replace(line, min_price=None, last_price=Decimal("1")), "sube")
    # A support that leaves the minimum at 950: 999 covers it, it goes down.
    assert _trend(replace(line, min_price=Decimal("950"), last_price=Decimal("999")), "baja")
    # 2026-12-04: a falling cost that has not settled is «transicion», not «baja».
    held = replace(line, last_price=Decimal("1200"), cost_transition=True)
    assert _trend(held, "transicion") and not _trend(held, "baja")
    assert not _trend(replace(held, last_price=Decimal("999")), "transicion")
    # Covering the floor but under the target is «objetivo»: alza, objetivo and encima split
    # the rows.
    covers = replace(
        line,
        last_price=Decimal("1100"),
        current_margin_with_support_pct=Decimal("0.19"),
        target_margin_pct=Decimal("0.25"),
    )
    assert _chip(covers, "objetivo") and not _chip(covers, "alza")
    assert not _chip(covers, "encima")


async def test_a_new_price_under_the_threshold_is_pointed_out(board, collaborator) -> None:
    """BI, 2026-12-14 (SKU 10360 of list 002, validated at +0,38 %): a new price that moves
    the current one less than the threshold, either way, is in the «bajo_umbral» chip until it
    is loaded. The chip is a known filter of the board."""

    await board.build(collaborator, "002")
    line = replace(
        (await board.rows(collaborator, BoardFilter(), 1, 50)).page.rows[0].line,
        last_price=Decimal("188788"),
        load_id=None,
    )

    assert _chip(replace(line, new_price=Decimal("189514")), "bajo_umbral")
    assert _chip(replace(line, new_price=Decimal("187000")), "bajo_umbral")
    # 1 % or more, no price, or already loaded: not pointed out.
    assert not _chip(replace(line, new_price=Decimal("190676")), "bajo_umbral")
    assert not _chip(replace(line, new_price=None), "bajo_umbral")
    assert not _chip(replace(line, new_price=Decimal("189514"), load_id=uuid4()), "bajo_umbral")

    result = await board.rows(collaborator, BoardFilter(chip="bajo_umbral"), 1, 50)
    assert "bajo_umbral" in result.page.counts


class FakeRuns:
    def __init__(self) -> None:
        self.runs: list[JobRun] = []

    async def queue(self, job, trigger, now, *, triggered_by=None):
        if any(run.job == job and run.status in OPEN_STATUSES for run in self.runs):
            raise ConflictError("abierta")
        run = JobRun(uuid4(), job, trigger, RunStatus.QUEUED, now, triggered_by=triggered_by)
        self.runs.append(run)
        return run

    async def latest(self, job):
        return next((run for run in reversed(self.runs) if run.job == job), None)


async def test_the_sync_is_a_background_job(board, collaborator) -> None:
    requested: list = []
    board.runs, board.request_run, board.jobs_enabled = FakeRuns(), requested.append, True

    run = await board.sync(collaborator)

    assert run.job == "main-lists-sync" and run.triggered_by == MAIN_MANAGER
    assert requested == [run.id]
    with pytest.raises(ConflictError, match="en cola o en curso"):
        await board.sync(collaborator)
    assert (await board.overview(collaborator)).sync == run
    board.jobs_enabled = False
    with pytest.raises(ConflictError, match="JOBS_ENABLED"):
        await board.sync(collaborator)
    with pytest.raises(ForbiddenError):
        await board.sync(person("otro@jdh.com.co"))


async def test_the_job_builds_every_list_and_one_failure_does_not_stop_it(
    board, service, warehouse
) -> None:
    # Only 001 and 002 have prices in the fake warehouse; the other main lists do not exist.
    result = await board.sync_all()

    by_code = {item["code"]: item for item in result["lists"]}
    assert by_code["001"]["status"] == "ok" and by_code["002"]["line_count"] == 2
    assert by_code["003"]["status"] == "error" and "003" in by_code["003"]["error"]
    assert any(error.startswith("003:") for error in result["errors"])
    # The last sales may take longer in the background.
    assert service.list_sales_timeout == 180.0
    current = await board.repository.current_updates("principal")
    assert {item.price_list_id for item in current} == {"001", "002"}
    assert all(item.created_by == "sincronizacion.listas@plataforma.jdh" for item in current)


async def test_a_price_is_validated_at_once(board, collaborator, analyst) -> None:
    # BI, 2026-12-02: whoever puts a price already reviewed it: validated at once, by them.
    await board.build(collaborator, "001")
    row = (await board.rows(analyst, BoardFilter(), 1, 50)).page.rows[0]

    by_analyst = await board.set_prices(
        analyst, [PriceInput(row.quotation_id, "2537", Decimal(4700))]
    )
    assert [(item.line.review_status, item.line.reviewed_by) for item in by_analyst.rows] == [
        ("validada", MAIN_APPROVER)
    ]
    # Someone who only manages the module too.
    by_collaborator = await board.set_prices(
        collaborator, [PriceInput(row.quotation_id, "2537", Decimal(4800))]
    )
    assert [(item.line.review_status, item.line.reviewed_by) for item in by_collaborator.rows] == [
        ("validada", MAIN_MANAGER)
    ]
    # Clearing the price unmarks it, whoever does it.
    cleared = await board.set_prices(analyst, [PriceInput(row.quotation_id, "2537", None)])
    assert cleared.rows[0].line.review_status == "sin_marcar"


async def test_a_loaded_price_siesa_does_not_have_goes_back_to_the_staging(
    board, review, warehouse, collaborator, analyst
) -> None:
    """BI, 2026-12-17 (SKU 10734 of list 001, loaded at $64,874 on 2026-12-15 while SIESA kept
    $55,143): a loaded row whose current price, synced after the load and on or after its
    activation date, is not the loaded one is «no_aplicada». Putting the same price on it
    again takes it back to «Por cargar»; it was stuck as «cargada»."""

    await board.build(collaborator, "001")
    row = (await board.rows(analyst, BoardFilter(), 1, 50)).page.rows[0]
    priced = await board.set_prices(analyst, [PriceInput(row.quotation_id, "2537", Decimal(4700))])
    line = priced.rows[0].line
    today = datetime.now(BOGOTA).date()
    await review.load(analyst, MAIN_LIST, "001", [line.id], today)

    # Not synced since the load: SIESA may not have it yet.
    loaded = (await board.rows(analyst, BoardFilter(), 1, 50)).page.rows[0]
    assert loaded.line.load_id is not None and not loaded.not_applied

    # Synced after the load and SIESA still has the old price.
    await board.build(collaborator, "001")
    page = (await board.rows(analyst, BoardFilter(chip="no_aplicada"), 1, 50)).page
    assert [item.line.sku for item in page.rows] == ["2537"] and page.rows[0].not_applied
    assert page.counts["no_aplicada"] == 1

    # A note keeps the flag in its answer.
    noted = await board.note(analyst, row.quotation_id, "2537", "Revisar en SIESA")
    assert noted.not_applied

    # The same price again: validated and back in the staging, out of the load.
    again = await board.set_prices(analyst, [PriceInput(row.quotation_id, "2537", Decimal(4700))])
    back = again.rows[0]
    assert back.line.load_id is None and back.line.is_staged and not back.not_applied
    assert (back.line.review_status, back.line.reviewed_by) == ("validada", MAIN_APPROVER)


async def test_a_loaded_price_siesa_has_stays_loaded(board, review, repository, analyst) -> None:
    """The same price on a loaded row SIESA took changes nothing: it stays «cargada»."""

    await board.build(analyst, "001")
    row = (await board.rows(analyst, BoardFilter(), 1, 50)).page.rows[0]
    priced = await board.set_prices(analyst, [PriceInput(row.quotation_id, "2537", Decimal(4700))])
    await review.load(
        analyst, MAIN_LIST, "001", [priced.rows[0].line.id], datetime.now(BOGOTA).date()
    )
    await board.build(analyst, "001")
    # SIESA took it: the sync read $4,700.
    detail = repository.items[row.quotation_id]
    repository.items[row.quotation_id] = replace(
        detail, lines=tuple(replace(line, last_price=Decimal(4700)) for line in detail.lines)
    )

    again = await board.set_prices(analyst, [PriceInput(row.quotation_id, "2537", Decimal(4700))])
    assert again.rows[0].line.load_id is not None and not again.rows[0].not_applied


def test_not_applied_waits_for_the_activation_date(board) -> None:
    """A load whose activation date is after the sync's day is not judged yet."""

    load_id = uuid4()
    built_at = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    load = PriceListLoad(
        load_id,
        MAIN_LIST,
        "001",
        None,
        date(2026, 12, 16),
        1,
        (),
        "a@jdh.com.co",
        datetime(2026, 12, 15, 19, 19, tzinfo=UTC),
    )
    line = SimpleNamespace(load_id=load_id, new_price=Decimal(64874), last_price=Decimal(55143))

    assert not_applied(line, load, built_at)  # type: ignore[arg-type]
    assert not not_applied(line, replace(load, activation_date=date(2026, 12, 17)), built_at)  # type: ignore[arg-type]
    # Marked after the sync.
    assert not not_applied(  # type: ignore[arg-type]
        line, replace(load, created_at=datetime(2026, 12, 16, 13, tzinfo=UTC)), built_at
    )
    # SIESA has it, or the row left the load.
    assert not not_applied(
        SimpleNamespace(**{**vars(line), "last_price": Decimal(64874)}), load, built_at
    )  # type: ignore[arg-type]
    assert not not_applied(SimpleNamespace(**{**vars(line), "load_id": uuid4()}), load, built_at)  # type: ignore[arg-type]


async def test_each_row_brings_its_latest_price_increase(board, masters, collaborator) -> None:
    increase = IncreaseInfo(
        sku="2537",
        increased_on=date(2026, 11, 15),
        notified_on=date(2026, 11, 1),
        old_cost=Decimal(3000),
        new_cost=Decimal(3150),
        variation_pct=Decimal("0.05"),
        status="subio",
        reason="MODIFICAR COTIZACION",
        pending=True,
        source="libro",
    )
    masters.latest = {"2537": increase}
    await board.build(collaborator, "001")
    await board.build(collaborator, "002")

    rows = (await board.rows(collaborator, BoardFilter(), 1, 50)).page.rows

    assert {(row.price_list_id, row.line.sku): row.increase for row in rows} == {
        ("001", "2537"): increase,
        ("002", "2537"): increase,
        ("002", "26278"): None,
    }
    # An edit's answer keeps it, so the tooltip does not go away.
    priced = await board.set_prices(
        collaborator, [PriceInput(rows[0].quotation_id, "2537", Decimal(4700))]
    )
    assert priced.rows[0].increase == increase


async def test_stocked_skus_missing_from_a_list_join_it_as_pending(
    board, repository, warehouse, insights, collaborator
) -> None:
    insights.stock_rows += [
        StockRow("29181", "MDE3", "CAVA MEDELLIN", "001", Decimal(1000), Decimal(990)),
        StockRow("28297", "OCC1", "PEREIRA PRINCIPAL", "002", Decimal(30), Decimal(30)),
    ]
    # BI, 2026-12-02: active, in stock in one of the list's warehouses and not on the list.
    warehouse.item_rows["29181"] = ItemInfo("29181", "Resma Carta", "UNID", Decimal(19), "359")
    warehouse.item_rows["28297"] = ItemInfo("28297", "Ramo Ponque", "UNID", Decimal(19), "359")
    warehouse.item_rows["11111"] = ItemInfo("11111", "Inactivo", "UNID", is_active=False)
    warehouse.stocked = {
        "2537": ("MDE1",),  # already on 001
        "29181": ("MDE3",),  # 001's warehouse
        "28297": ("OCC1",),  # 002's warehouse, not 001's
        "11111": ("MDE1",),  # inactive: never pending
    }

    await board.build(collaborator, "001")
    await board.build(collaborator, "002")

    def lines(code):
        detail = next(
            item
            for item in repository.items.values()
            if item.quotation.kind == "principal" and item.quotation.price_list_id == code
        )
        return {line.sku: line.origin for line in detail.lines}

    assert lines("001") == {"2537": "lista", "29181": "agregado"}
    assert lines("002") == {"2537": "lista", "26278": "lista", "28297": "agregado"}
    pending = await board.rows(collaborator, BoardFilter(not_listed=True), 1, 50)
    assert [(row.price_list_id, row.line.sku) for row in pending.page.rows] == [
        ("001", "29181"),
        ("002", "28297"),
    ]
    unpriced = await board.rows(collaborator, BoardFilter(without_list_price=True), 1, 50)
    # A pending row is not «sin precio»: that one is on the list without a price.
    assert not {row.line.sku for row in unpriced.page.rows} & {"29181", "28297"}
    overview = {item.code: item for item in (await board.overview(collaborator)).lists}
    assert overview["001"].counts["por_asignar"] == 1
    # It is priced like any row and goes to validation.
    priced = await board.set_prices(
        collaborator, [PriceInput(pending.page.rows[0].quotation_id, "29181", Decimal(12926))]
    )
    assert priced.done == 1 and priced.rows[0].line.review_status == "validada"

    # Out of stock: the one someone priced stays; the untouched one leaves.
    warehouse.stocked = {"2537": ("MDE1",)}
    await board.build(collaborator, "001")
    await board.build(collaborator, "002")
    assert lines("001") == {"2537": "lista", "29181": "agregado"}
    assert lines("002") == {"2537": "lista", "26278": "lista"}

    # Once SIESA has its price it is a list row again, not a second one.
    warehouse.list_item_rows["001"].append(ListItem(warehouse.item_rows["29181"], Decimal(12926)))
    await board.build(collaborator, "001")
    assert lines("001") == {"2537": "lista", "29181": "lista"}


async def test_pending_items_stay_when_the_warehouse_does_not_answer(
    board, repository, warehouse, collaborator
) -> None:
    warehouse.item_rows["29181"] = ItemInfo("29181", "Resma Carta", "UNID", Decimal(19), "359")
    warehouse.stocked = {"29181": ("MDE1",)}
    await board.build(collaborator, "001")

    warehouse.stocked_down = True
    built = await board.build(collaborator, "001")

    detail = repository.items[built.quotation_id]
    assert {line.sku: line.origin for line in detail.lines} == {
        "2537": "lista",
        "29181": "agregado",
    }


async def test_select_every_row_of_a_filter(board, collaborator) -> None:
    await board.build(collaborator, "001")
    await board.build(collaborator, "002")

    keys = await board.keys(collaborator, BoardFilter(q="ginebra"))

    assert [key.sku for key in keys] == ["26278"]
    assert MAIN_LIST == "principal"
