"""The service of Inventarios: checked filters, the table by center and the references."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from app.modules.inventory.application.service import InventoryService
from tests.modules.inventory.fakes import TAKEN, FakeStockSource, FixedCalendar, center


def _service(source: FakeStockSource | None = None) -> InventoryService:
    return InventoryService(source or FakeStockSource(), FixedCalendar())


def test_the_defaults_leave_the_promotional_warehouses_out() -> None:
    filters = _service().filters(co=" 001 ", channel="  ")

    assert filters.segments == ("bp", "bsp", "otras")
    assert filters.co == "001" and filters.channel is None
    assert (filters.window_days, filters.overstock_days, filters.basis) == (90, 60, "calendario")


def test_the_segments_keep_their_order_and_drop_repeats() -> None:
    filters = _service().filters(segments=["otras", "BP", "bp", "promocional"])

    assert filters.segments == ("bp", "promocional", "otras")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"segments": ["bodega"]},
        {"window_days": 0},
        {"window_days": 366},
        {"overstock_days": 0},
        {"basis": "semanas"},
    ],
)
def test_wrong_filters_are_refused(kwargs) -> None:
    with pytest.raises(InvalidInputError):
        _service().filters(**kwargs)


def test_the_summary_orders_the_centers_and_adds_the_nation() -> None:
    service = _service()

    summary = asyncio.run(service.summary(service.filters()))

    assert [row.co for row in summary.rows] == ["001", "003"]
    assert summary.rows[0].name == "ANTIOQUIA"
    assert round(summary.rows[0].days) == 28  # 9871 / (32214 / 90)
    assert round(summary.rows[0].working_days) == 23  # 74 working days
    total = summary.total
    assert total.co is None and total.name == "Nacional"
    assert total.stock == Decimal(9871 + 8052) and total.cost == Decimal(32214 + 22079)
    assert total.out_of_stock == 1460 and total.overstock == 2
    assert total.stock_by_segment["bp"] == Decimal(9871 + 8052)
    assert (summary.window.since, summary.window.until) == (date(2026, 9, 8), date(2026, 12, 6))
    assert summary.stock_taken_at == TAKEN


def test_a_center_without_sales_has_no_days() -> None:
    service = _service(FakeStockSource([center("007", "0", "0")]))

    summary = asyncio.run(service.summary(service.filters()))

    assert summary.rows[0].days is None and summary.total.days is None


def test_the_items_page_turns_into_an_offset() -> None:
    source = FakeStockSource()
    service = _service(source)

    found = asyncio.run(
        service.items(service.filters(), status="agotada", search=" aceite ", page=3, size=20)
    )

    assert found.page.total == 1
    kind, _, window, status, search, sort, descending, offset = source.asked[-1]
    assert (kind, status, search, sort, descending, offset) == (
        "items",
        "agotada",
        "aceite",
        "value",
        True,
        40,
    )
    assert window.calendar_days == 90


@pytest.mark.parametrize(
    "kwargs", [{"status": "vencida"}, {"sort": "precio"}, {"page": 0}, {"size": 201}]
)
def test_wrong_item_requests_are_refused(kwargs) -> None:
    service = _service()

    with pytest.raises(InvalidInputError):
        asyncio.run(service.items(service.filters(), **kwargs))
