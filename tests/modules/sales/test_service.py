"""Ventas y márgenes: the months the copy reads, the filters, the cards and the breakdowns."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from app.modules.sales.application.service import SalesService
from app.modules.sales.domain.entities import Totals, months_to_load
from tests.modules.sales.fakes import NOW, TODAY, FakeSalesRepository, FakeSalesSource


def _service(repository=None, source=None, start=date(2026, 1, 1), per_run=2) -> SalesService:
    return SalesService(
        repository or FakeSalesRepository(),
        source or FakeSalesSource(),
        today=lambda: TODAY,
        start_date=start,
        months_per_run=per_run,
        max_range_days=400,
        clock=lambda: NOW,
    )


def test_a_run_reads_this_month_the_last_one_and_the_oldest_missing() -> None:
    loaded = {date(2026, 1, 1), date(2026, 3, 1)}

    months = months_to_load(TODAY, loaded, date(2026, 1, 1), 2)

    assert months == [date(2026, 2, 1), date(2026, 4, 1), date(2026, 11, 1), date(2026, 12, 1)]
    assert months_to_load(TODAY, set(), date(2026, 12, 1), 6) == [date(2026, 12, 1)]


def test_the_margin_and_its_share_of_the_sale() -> None:
    totals = Totals(Decimal(29274.6), Decimal(24217.0))

    assert round(totals.margin, 1) == Decimal("5057.6")
    assert round(totals.margin_pct, 3) == Decimal("0.173")
    assert Totals().margin_pct is None


def test_the_sync_copies_the_months_and_the_references() -> None:
    repository = FakeSalesRepository(loaded=[date(2026, 2, 1)])
    source = FakeSalesSource()
    service = _service(repository, source)

    report = asyncio.run(service.sync())

    assert [since for since, _ in source.asked] == [
        date(2026, 1, 1),
        date(2026, 3, 1),
        date(2026, 11, 1),
        date(2026, 12, 1),
    ]
    assert source.asked[-1][1] == TODAY  # the month in course up to today
    assert [load.month for load in report.months][-1] == date(2026, 12, 1)
    # The commercial discounts are copied but the load's sale leaves them out.
    assert report.months[0].sales == Decimal(100) and report.months[0].rows == 2
    assert report.missing[0] == date(2026, 4, 1)
    assert repository.references[1] == [("001", "ANTIOQUIA")]


def test_the_filters_by_default_and_checked() -> None:
    service = _service()

    filters = service.filters(co="1", segments=["BP", "bp"], warehouses=[" MDE25 "])

    assert (filters.since, filters.until) == (date(2026, 1, 1), TODAY)
    assert filters.co == "001" and filters.segments == ("bp",)
    assert filters.warehouses == ("MDE25",) and filters.include_discounts is False
    assert service.filters(discounts="incluir").include_discounts is True
    # The four segments are every warehouse: no filter, lines without a warehouse included.
    every = service.filters(segments=["bp", "bsp", "promocional", "otras"])
    assert every.segments == () and every.warehouses == ()
    # Before the copy starts the range is cut to it.
    assert service.filters(since=date(2025, 12, 1)).since == date(2026, 1, 1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"since": date(2026, 5, 1), "until": date(2026, 4, 1)},
        {"since": date(2025, 1, 1), "until": date(2026, 12, 1)},
        {"segments": ["bodega"]},
        {"discounts": "a veces"},
        {"warehouses": [f"B{number}" for number in range(101)]},
    ],
)
def test_wrong_filters_are_refused(kwargs) -> None:
    with pytest.raises(InvalidInputError):
        _service().filters(**kwargs)


def test_the_summary_says_which_months_are_missing() -> None:
    repository = FakeSalesRepository(loaded=[date(2026, 10, 1), date(2026, 11, 1)])
    service = _service(repository)

    summary = asyncio.run(
        service.summary(service.filters(since=date(2026, 9, 1), until=date(2026, 11, 30)), "mes")
    )

    assert summary.totals.sales == Decimal(400) and summary.periods[0].period == "2026-11"
    assert summary.missing_months == [date(2026, 9, 1)]
    assert summary.copied_until == NOW.date()
    with pytest.raises(InvalidInputError):
        asyncio.run(service.summary(service.filters(), "semana"))


def test_the_breakdown_names_the_rows_without_value_and_their_share() -> None:
    repository = FakeSalesRepository()
    service = _service(repository)

    found = asyncio.run(service.breakdown(service.filters(), "canal", sort="margin", page=2))

    assert [(row.key, row.name) for row in found.rows] == [
        ("001", "ANTIOQUIA"),
        (None, "Sin canal"),
    ]
    assert found.rows[0].share == Decimal(300) / Decimal(400) and found.count == 2
    assert repository.asked[0][2:] == ("canal", "margin", True, 50, 50)


@pytest.mark.parametrize(
    "kwargs", [{"by": "cliente"}, {"by": "co", "sort": "precio"}, {"by": "co", "size": 501}]
)
def test_wrong_breakdowns_are_refused(kwargs) -> None:
    service = _service()
    by = kwargs.pop("by")

    with pytest.raises(InvalidInputError):
        asyncio.run(service.breakdown(service.filters(), by, **kwargs))
