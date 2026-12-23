"""The service of Inventarios: checked filters, the breakdowns and the references."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from app.modules.inventory.application.service import InventoryService
from tests.modules.inventory.fakes import TAKEN, FakeStockSource, FixedCalendar, group


def _service(source: FakeStockSource | None = None) -> InventoryService:
    return InventoryService(source or FakeStockSource(), FixedCalendar())


def test_the_defaults_leave_the_promotional_warehouses_out() -> None:
    filters = _service().filters(co=" 001 ", channel="  ")

    assert filters.segments == ("bp", "bsp", "otras") and filters.warehouses == ()
    assert filters.co == "001" and filters.channel is None
    assert (filters.window_days, filters.overstock_days, filters.basis) == (30, 60, "calendario")


def test_the_window_is_always_thirty_calendar_days() -> None:
    service = InventoryService(FakeStockSource(), FixedCalendar(), default_window_days=30)

    filters = service.filters(segments=["bp"])
    window = service.window(filters)

    assert (filters.window_days, filters.basis) == (30, "calendario")
    assert window.calendar_days == 30 and (window.until - window.since).days == 29


def test_the_segments_keep_their_order_and_drop_repeats() -> None:
    filters = _service().filters(segments=["otras", "BP", "bp", "promocional"])

    assert filters.segments == ("bp", "promocional", "otras")


def test_single_warehouses_add_to_the_segments_or_stand_alone() -> None:
    service = _service()

    both = service.filters(segments=["bp"], warehouses=["MDE25", " MDE7 ", "MDE25"])
    alone = service.filters(warehouses=["MDE27"])

    assert both.segments == ("bp",) and both.warehouses == ("MDE25", "MDE7")
    # Single warehouses without segments count alone: no default segments are added.
    assert alone.segments == () and alone.warehouses == ("MDE27",)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"segments": ["bodega"]},
        {"warehouses": [f"B{number}" for number in range(101)]},
        {"overstock_days": 0},
    ],
)
def test_wrong_filters_are_refused(kwargs) -> None:
    with pytest.raises(InvalidInputError):
        _service().filters(**kwargs)


def test_the_summary_orders_the_centers_and_adds_the_nation() -> None:
    source = FakeStockSource()
    service = _service(source)

    summary = asyncio.run(service.summary(service.filters()))

    assert source.asked[-1][3] == "co" and summary.by == "co"
    assert [row.key for row in summary.rows] == ["001", "003"]
    assert summary.rows[0].name == "ANTIOQUIA" and summary.rows[0].co == "001"
    assert round(summary.rows[0].days) == 9  # 9871 / (32214 / 30)
    assert round(summary.rows[0].working_days) == 7  # 24 working days
    total = summary.total
    assert total.key is None and total.name == "Nacional"
    assert total.stock == Decimal(9871 + 8052) and total.cost == Decimal(32214 + 22079)
    assert total.out_of_stock == 1460 and total.overstock == 2
    assert total.stock_by_segment["bp"] == Decimal(9871 + 8052)
    assert (summary.window.since, summary.window.until) == (date(2026, 11, 7), date(2026, 12, 6))
    assert summary.stock_taken_at == TAKEN


def test_product_groups_go_by_stock_with_the_rows_without_value_last() -> None:
    source = FakeStockSource(
        [
            group(None, "50", "10"),
            group("ASEO", "5901", "17859"),
            group("ALIMENTOS", "16023", "52556"),
        ]
    )
    service = _service(source)

    summary = asyncio.run(service.summary(service.filters(), "categoria"))

    assert [row.key for row in summary.rows] == ["ALIMENTOS", "ASEO", None]
    assert summary.rows[0].name == "ALIMENTOS"
    assert summary.rows[-1].name == "Sin categoría"


def test_an_unknown_breakdown_is_refused() -> None:
    service = _service()

    with pytest.raises(InvalidInputError):
        asyncio.run(service.summary(service.filters(), "cliente"))


def test_a_row_without_sales_has_no_days() -> None:
    service = _service(FakeStockSource([group("007", "0", "0")]))

    summary = asyncio.run(service.summary(service.filters()))

    assert summary.rows[0].days is None and summary.total.days is None


def test_the_items_page_turns_into_an_offset() -> None:
    source = FakeStockSource()
    service = _service(source)

    found = asyncio.run(
        service.items(
            service.filters(),
            by_warehouse=True,
            status="agotada",
            search=" aceite ",
            page=3,
            size=20,
        )
    )

    assert found.page.total == 1 and found.page.items[0].warehouse == "MDE1"
    kind, _, window, by_warehouse, status, search, sort, descending, offset = source.asked[-1]
    assert (kind, by_warehouse, status, search, sort, descending, offset) == (
        "items",
        True,
        "agotada",
        "aceite",
        "value",
        True,
        40,
    )
    assert window.calendar_days == 30


@pytest.mark.parametrize(
    "kwargs", [{"status": "vencida"}, {"sort": "precio"}, {"page": 0}, {"size": 201}]
)
def test_wrong_item_requests_are_refused(kwargs) -> None:
    service = _service()

    with pytest.raises(InvalidInputError):
        asyncio.run(service.items(service.filters(), **kwargs))
