"""Opt-in: Nivel de servicio de proveedores on PostgreSQL migrated to head (0107 seeds both
catalogs of reasons).

Runs with ``COSTS_TEST_DATABASE_URL`` (never the shared database). The lines are fulfilled in
2001 and the suppliers' NIT are tagged, so the test only ever sees its own rows.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count
from uuid import uuid4

import pytest
from sqlalchemy import Date, Integer, delete, literal, select

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.infrastructure.database import Database
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_service_level.application.access import SupplierServiceLevelAccess
from app.modules.supplier_service_level.application.service import SupplierServiceLevelService
from app.modules.supplier_service_level.domain.entities import (
    DELAY,
    DIMENSIONS,
    GROUP_SORTS,
    LATE,
    LINE_SORTS,
    NO_ENTRY,
    NO_LEAD_TIME,
    ON_TIME,
    ORDER_SORTS,
    SHORTAGE,
    LeadTime,
    LineFilters,
    OrderFilters,
    deadline,
)
from app.modules.supplier_service_level.infrastructure.models import (
    SupplierSlLeadTimeModel,
    SupplierSlLineModel,
    SupplierSlMonthModel,
    SupplierSlOrderCorrectionModel,
    SupplierSlOrderModel,
)
from app.modules.supplier_service_level.infrastructure.repository import (
    SqlAlchemySupplierServiceLevelRepository,
    _business_deadline,
)
from tests.modules.supplier_service_level.fakes import FakePolicy, FakeSource, entry, header, line

pytestmark = pytest.mark.skipif(
    not os.getenv("COSTS_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

BUYER = Principal(uuid4(), "compras@jdh.com.co", "Compras", False)
NOVELTIES = Principal(uuid4(), "novedades@jdh.com.co", "Novedades", False)
READER = Principal(uuid4(), "lector@jdh.com.co", "Lector", False)
TODAY = date(2001, 5, 10)
MAY = (date(2001, 5, 1), TODAY)


class World:
    def __init__(self, database: Database, tag: str) -> None:
        self.tag = tag
        base = int(tag, 16) % 10_000_000 + 10_000_000
        self.doc = {name: f"ODC-{base + offset}" for offset, name in enumerate("abcdef")}
        self.nit_a = f"9{base}"
        self.nit_b = f"8{base}"
        a, b = self.nit_a, self.nit_b
        # Order a (2001-05-01): one line on time, one late and short.
        self.on_time = line(
            f"{tag}-1",
            document=self.doc["a"],
            ordered_on=date(2001, 5, 1),
            fulfilled_on=date(2001, 5, 8),
            sku="s1",
            nit=a,
        )
        self.late_short = line(
            f"{tag}-2",
            document=self.doc["a"],
            ordered_on=date(2001, 5, 1),
            fulfilled_on=date(2001, 5, 8),
            sku="s2",
            nit=a,
            received="6",
        )
        # Order b (05-05) is the rest of order a: its date counts (05-01), so it is late.
        self.rest = line(
            f"{tag}-3",
            document=self.doc["b"],
            ordered_on=date(2001, 5, 5),
            fulfilled_on=date(2001, 5, 9),
            sku="s3",
            nit=a,
            reference=self.doc["a"].split("-")[1],
        )
        # Order c of another supplier in C.O. 002: a reference that is no order of it, and no
        # delivery days.
        self.review = line(
            f"{tag}-4",
            document=self.doc["c"],
            co="002",
            ordered_on=date(2001, 5, 4),
            fulfilled_on=date(2001, 5, 9),
            sku="s4",
            nit=b,
            reference="99999999",
        )
        # Order d: nothing arrived.
        self.nothing = line(
            f"{tag}-5",
            document=self.doc["d"],
            ordered_on=date(2001, 5, 2),
            fulfilled_on=date(2001, 5, 9),
            sku="s5",
            nit=a,
            received="0",
        )
        self.source = FakeSource(
            lines=[self.on_time, self.late_short, self.rest, self.review, self.nothing],
            headers=[
                header(self.doc["a"], ordered_on=date(2001, 5, 1), nit=a),
                header(self.doc["e"], co="002", ordered_on=date(2001, 4, 20), nit=b),
            ],
            entries=[
                entry(self.on_time, date(2001, 5, 4)),
                # Late by its first delivery (on time is the first one, even partial).
                entry(self.late_short, date(2001, 5, 7), date(2001, 5, 9)),
                entry(self.rest, date(2001, 5, 8)),
                entry(self.review, date(2001, 5, 6)),
            ],
        )
        # Calendar days keep the dates of this world easy to read.
        self.repository = SqlAlchemySupplierServiceLevelRepository(database, business_days=False)
        ticks = count()
        self.service = SupplierServiceLevelService(
            self.repository,
            self.source,
            SupplierServiceLevelAccess(
                service_level=FakePolicy({BUYER.email}, {READER.email}),
                novelties=FakePolicy({NOVELTIES.email}),
            ),
            sync_days=45,
            orders_days=200,
            start_date=date(2001, 5, 1),
            max_range_days=370,
            today=lambda: TODAY,
            clock=lambda: datetime(2001, 5, 10, 12, tzinfo=UTC) + timedelta(seconds=next(ticks)),
        )

    def mine(self, **values) -> LineFilters:
        # The test's lines are its suppliers' (tagged NIT).
        return LineFilters(since=MAY[0], until=MAY[1], **values)


@pytest.fixture
async def world():
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    tag = uuid4().hex[:8]
    created = World(database, tag)
    yield created
    async with database.session_factory() as session, session.begin():
        nits = [created.nit_a, created.nit_b]
        documents = list(created.doc.values())
        await session.execute(
            delete(SupplierSlLineModel).where(SupplierSlLineModel.supplier_nit.in_(nits))
        )
        await session.execute(
            delete(SupplierSlOrderModel).where(SupplierSlOrderModel.document.in_(documents))
        )
        await session.execute(
            delete(SupplierSlOrderCorrectionModel).where(
                SupplierSlOrderCorrectionModel.document.in_(documents)
            )
        )
        await session.execute(
            delete(SupplierSlLeadTimeModel).where(SupplierSlLeadTimeModel.nit.in_(nits))
        )
        await session.execute(
            delete(SupplierSlMonthModel).where(SupplierSlMonthModel.period < date(2002, 1, 1))
        )
    await database.dispose()


async def _set_up(world: World) -> None:
    await world.repository.save_lead_times(
        [LeadTime("001", world.nit_a, "PROVEEDOR A", 5, "DIRECTA")], replace=False
    )
    report = await world.service.sync()
    assert report["read"] == 5 and report["with_entries"] == 4
    assert report["references_found"] == 1 and report["references_to_review"] == 1


def _by_key(rows):
    return {row.line.line_key: row for row in rows}


async def _lines(world: World, **filters):
    nit_lines = []
    for nit in (world.nit_a, world.nit_b):
        page = await world.service.lines(world.mine(supplier=nit, **filters), "sku", False, 1, 200)
        nit_lines.extend(page.items)
    return _by_key(nit_lines)


async def test_the_job_copies_lines_with_their_entries_and_original_orders(world) -> None:
    await _set_up(world)

    rows = await _lines(world)

    assert rows[world.on_time.line_key].status == ON_TIME
    late = rows[world.late_short.line_key]
    assert late.status == LATE and late.days_late == 1
    assert late.line.first_entry_on == date(2001, 5, 7)
    assert late.line.last_entry_on == date(2001, 5, 9)
    rest = rows[world.rest.line_key]
    assert rest.date_source == "automatica" and rest.original_document == world.doc["a"]
    assert rest.effective_date == date(2001, 5, 1) and rest.status == LATE
    review = rows[world.review.line_key]
    assert review.date_source == "por_revisar" and review.status == NO_LEAD_TIME
    assert rows[world.nothing.line_key].status == NO_ENTRY


async def test_the_kpis_count_lines_on_time_value_received_and_dates(world) -> None:
    await _set_up(world)

    totals_a = (
        await world.service.lines(world.mine(supplier=world.nit_a), "sku", False, 1, 50)
    ).totals
    totals_b = (
        await world.service.lines(world.mine(supplier=world.nit_b), "sku", False, 1, 50)
    ).totals

    assert (totals_a.lines, totals_a.on_time, totals_a.late, totals_a.no_entry) == (4, 1, 2, 1)
    assert totals_a.value == Decimal(4000) and totals_a.value_pending == Decimal(1400)
    # The short line with an entry took «AGOTADO» on its own (2026-12-18); the one with nothing
    # entered has no reason.
    assert totals_a.lines_pending == 2 and totals_a.pending_without_reason == 1
    assert totals_a.late_without_reason == 2 and totals_a.dates_automatic == 1
    assert (totals_b.no_lead_time, totals_b.dates_to_review) == (1, 1)
    for sort in LINE_SORTS:
        for descending in (True, False):
            await world.service.lines(world.mine(supplier=world.nit_a), sort, descending, 1, 2)
    filtered = await world.service.lines(
        world.mine(supplier=world.nit_a, shortage_without_reason=True), "sku", False, 1, 50
    )
    # The short line with an entry is «AGOTADO» already (2026-12-18).
    assert {row.line.line_key for row in filtered.items} == {world.nothing.line_key}
    late_only = await world.service.lines(
        world.mine(supplier=world.nit_a, status=LATE), "days_late", True, 1, 50
    )
    assert [row.days_late for row in late_only.items] == [2, 1]


async def test_reasons_go_only_where_they_apply(world) -> None:
    await _set_up(world)
    delay = (await world.service.reasons(DELAY))[0]
    shortage = (await world.service.reasons(SHORTAGE))[0]

    with pytest.raises(InvalidInputError, match="no están incumplidas"):
        await world.service.set_reason(BUYER, DELAY, [world.on_time.line_key], delay.id)
    with pytest.raises(InvalidInputError, match="no tienen cantidad pendiente"):
        await world.service.set_reason(BUYER, SHORTAGE, [world.on_time.line_key], shortage.id)
    with pytest.raises(InvalidInputError, match="no es de"):
        await world.service.set_reason(BUYER, DELAY, [world.late_short.line_key], shortage.id)
    with pytest.raises(ForbiddenError):
        await world.service.set_reason(READER, DELAY, [world.late_short.line_key], delay.id)
    with pytest.raises(ForbiddenError):
        await world.service.set_reason(
            NOVELTIES, SHORTAGE, [world.late_short.line_key], shortage.id
        )
    with pytest.raises(NotFoundError):
        await world.service.set_reason(BUYER, DELAY, ["nada"], delay.id)

    [row] = await world.service.set_reason(BUYER, DELAY, [world.late_short.line_key], delay.id)
    [row] = await world.service.set_reason(
        BUYER, SHORTAGE, [world.late_short.line_key], shortage.id
    )
    row = await world.service.set_note(BUYER, world.late_short.line_key, "  llegó  en dos viajes ")

    assert row.delay_reason.id == delay.id and row.shortage_reason.id == shortage.id
    assert row.note == "llegó en dos viajes" and row.note_by == BUYER.email
    # Taking every mark away leaves the line without any.
    await world.service.set_reason(BUYER, DELAY, [world.late_short.line_key], None)
    await world.service.set_reason(BUYER, SHORTAGE, [world.late_short.line_key], None)
    row = await world.service.set_note(BUYER, world.late_short.line_key, "")
    assert row.delay_reason is None and row.shortage_reason is None and row.note is None


async def test_late_orders_take_one_reason_for_all_their_late_lines(world) -> None:
    await _set_up(world)
    delay = (await world.service.reasons(DELAY))[0]
    orders = OrderFilters(since=MAY[0], until=MAY[1], supplier=world.nit_a)

    page = await world.service.orders(orders, "late_lines", True, 1, 50)

    assert {(item.document, item.late_lines) for item in page.items} == {
        (world.doc["a"], 1),
        (world.doc["b"], 1),
    }
    assert all(item.reason is None and not item.mixed_reasons for item in page.items)
    for sort in ORDER_SORTS:
        await world.service.orders(orders, sort, False, 1, 1)

    updated = await world.service.assign_orders(
        NOVELTIES, [("1", world.doc["a"]), ("001", world.doc["b"])], delay.id
    )
    page = await world.service.orders(orders, "document", False, 1, 50)

    assert updated == 2
    assert all(item.reason.id == delay.id for item in page.items)
    without = await world.service.orders(
        OrderFilters(since=MAY[0], until=MAY[1], supplier=world.nit_a, without_reason=True),
        "document",
        False,
        1,
        50,
    )
    assert without.items == [] and without.totals.late_without_reason == 0
    with pytest.raises(InvalidInputError, match="no tienen líneas incumplidas"):
        await world.service.assign_orders(NOVELTIES, [("001", world.doc["d"])], delay.id)
    with pytest.raises(ForbiddenError):
        await world.service.assign_orders(READER, [("001", world.doc["a"])], delay.id)


async def test_the_original_order_is_typed_by_hand_and_checked(world) -> None:
    await _set_up(world)

    with pytest.raises(InvalidInputError, match="otro proveedor"):
        await world.service.correct_order(BUYER, "002", world.doc["c"], world.doc["a"])
    with pytest.raises(InvalidInputError, match="no existe"):
        await world.service.correct_order(BUYER, "002", world.doc["c"], "ODC-1")
    with pytest.raises(NotFoundError):
        await world.service.correct_order(BUYER, "002", "ODC-1", world.doc["e"])
    with pytest.raises(ForbiddenError):
        await world.service.correct_order(NOVELTIES, "002", world.doc["c"], world.doc["e"])

    result = await world.service.correct_order(BUYER, "2", world.doc["c"], world.doc["e"])

    [row] = result.lines
    assert result.correction.original_date == date(2001, 4, 20)
    assert row.date_source == "manual" and row.effective_date == date(2001, 4, 20)
    totals = (
        await world.service.lines(world.mine(supplier=world.nit_b), "sku", False, 1, 9)
    ).totals
    assert totals.dates_manual == 1 and totals.dates_to_review == 0
    # A delivery time for the supplier in 002 decides its status now.
    await world.service.save_lead_time(BUYER, "2", world.nit_b, "PROVEEDOR B", 10, "TRASLADO")
    [row] = (await world.service.lines(world.mine(supplier=world.nit_b), "sku", False, 1, 9)).items
    assert row.status == LATE and row.deadline == date(2001, 4, 30)

    cleared = await world.service.correct_order(BUYER, "002", world.doc["c"], None)
    assert cleared.correction is None and cleared.lines[0].date_source == "por_revisar"


async def test_a_line_gone_from_the_warehouse_goes_or_stays_voided(world) -> None:
    await _set_up(world)
    shortage = (await world.service.reasons(SHORTAGE))[0]
    await world.service.set_reason(BUYER, SHORTAGE, [world.late_short.line_key], shortage.id)
    world.source.rows = [world.on_time, world.rest, world.review]

    report = await world.service.sync()

    assert report["removed"] == 1 and report["voided"] == 1
    rows = await _lines(world)
    assert world.nothing.line_key not in rows and world.late_short.line_key not in rows


async def test_delivery_times_are_listed_saved_and_deleted(world) -> None:
    saved = await world.service.upload_lead_times(
        BUYER,
        [
            LeadTime("001", world.nit_a, "PROVEEDOR A", 5, "DIRECTA"),
            LeadTime("003", world.nit_a, "PROVEEDOR A", 15, "TRASLADO"),
        ],
        ["Fila 9: falta el C.O. o el NIT"],
        replace_all=False,
    )

    page = await world.service.lead_times(None, world.nit_a, 1, 50)

    assert saved.saved == 2 and saved.problems == ["Fila 9: falta el C.O. o el NIT"]
    assert [(item.co, item.days) for item in page.items] == [("001", 5), ("003", 15)]
    assert page.items[0].updated_by == BUYER.email
    await world.service.delete_lead_time(BUYER, "3", world.nit_a)
    with pytest.raises(NotFoundError):
        await world.service.delete_lead_time(BUYER, "3", world.nit_a)
    with pytest.raises(ForbiddenError):
        await world.service.save_lead_time(NOVELTIES, "1", world.nit_a, None, 3, None)
    with pytest.raises(InvalidInputError, match="Tipo de entrega"):
        await world.service.save_lead_time(BUYER, "1", world.nit_a, None, 3, "AEREA")


async def test_the_sql_counts_working_days_like_python() -> None:
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    starts = [date(2026, 11, 22) + timedelta(days=offset) for offset in range(8)]
    grid = [(start, days) for start in starts for days in (0, 1, 2, 5, 6, 7, 8, 12, 15, 30)]
    try:
        async with database.session_factory() as session:
            for start, days in grid:
                found = await session.scalar(
                    select(_business_deadline(literal(start, Date), literal(days, Integer)))
                )
                assert found == deadline(start, days, business_days=True), (start, days)
    finally:
        await database.dispose()


async def test_the_dashboard_counts_otif_by_order(world) -> None:
    await _set_up(world)

    board = await world.service.dashboard(world.mine(supplier=world.nit_a))

    kpis = board.totals
    # Orders a (on time by its first delivery, short), b (late, complete) and d (nothing came).
    assert (kpis.orders, kpis.admitted, kpis.on_time, kpis.in_full, kpis.otif) == (3, 3, 1, 1, 0)
    assert kpis.on_time_ratio == kpis.in_full_ratio == Decimal(1) / 3
    assert kpis.otif_ratio == Decimal(1) / 9
    assert (kpis.lines, kpis.lines_pending, kpis.lines_on_time, kpis.lines_late) == (4, 2, 1, 2)
    assert (kpis.qty, kpis.qty_pending, kpis.value, kpis.value_pending) == (40, 14, 4000, 1400)
    assert kpis.lines_ratio == Decimal("0.5") and kpis.items == 4
    assert [(row.key, row.totals.orders) for row in board.by_co] == [("001", 3)]


async def test_the_dashboard_tables_and_their_filters(world) -> None:
    await _set_up(world)
    mine = world.mine(supplier=world.nit_a)

    suppliers = await world.service.breakdown(
        world.mine(co="001"), "supplier", "value", True, 1, 50
    )
    by_class = await world.service.breakdown(mine, "item_class", "key", False, 1, 50)
    a_only = await world.service.dashboard(world.mine(supplier_class="A"))
    delay = await world.service.breakdown(mine, "delay_reason", "lines", True, 1, 50)
    shortage = await world.service.breakdown(mine, "shortage_reason", "lines", True, 1, 50)
    pairs = await world.service.breakdown(mine, "supplier_item", "key", False, 1, 50)

    # 4,000 of 5,000 ordered in the period: supplier A (80 %); the other one D.
    assert [(row.key, row.supplier_class) for row in suppliers.items] == [(world.nit_a, "A")]
    assert [(row.key, row.totals.items) for row in by_class.items] == [("A", 3), ("D", 1)]
    assert a_only.totals.lines == 4
    assert [(row.name, row.totals.lines) for row in delay.items] == [("SIN MOTIVO", 2)]
    assert [(row.name, row.totals.lines) for row in shortage.items] == [
        ("AGOTADO", 1),
        ("SIN MOTIVO", 1),
    ]
    assert sorted(row.detail_key for row in pairs.items) == ["s1", "s2", "s3", "s5"]
    for dimension in DIMENSIONS:
        for sort in GROUP_SORTS:
            await world.service.breakdown(mine, dimension, sort, True, 1, 5)
    lines = await world.service.lines(world.mine(item_class="D"), "sku", False, 1, 50)
    # Five references of 1,000 each: the first four reach 80 % (A), the last one is D.
    assert [row.line.sku for row in lines.items] == ["s5"]
