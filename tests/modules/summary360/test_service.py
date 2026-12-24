"""Resumen 360: the figures of the page and what it does when the warehouse is slow."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from tests.modules.summary360.fakes import TODAY, FakeSummarySource, service


def test_this_year_by_default_with_every_card() -> None:
    summary = service()
    result = asyncio.run(summary.summary(summary.filters()))
    data = result.summary

    assert (data.filters.since, data.filters.until, data.days) == (date(2026, 1, 1), TODAY, 341)
    # The stock is the open month's cut; the days, the sellable over the period's daily cost.
    assert data.stock is not None and data.stock.cutoff == TODAY
    assert data.inventory_days == Decimal(1100) * 341 / Decimal(330)
    # Committed capital: the stock and the pending orders (600 + 400 + 1000 + 10).
    assert data.pending_value == Decimal(2010) and data.pending_lines == 4
    assert data.pending_old_value == Decimal(410)
    assert data.committed_capital == Decimal(1200 + 2010)
    # Payables at the end of the period; days of payment over the purchases with VAT.
    assert data.payables is not None and data.payables.cutoff == TODAY
    assert data.payment_days == Decimal(150)
    assert data.net_capital == Decimal(1100 - 1500)
    assert (data.sales.sales, data.sales.cost) == (Decimal(400), Decimal(330))
    assert data.purchases_net == Decimal(30)
    assert result.warnings == []


def test_the_months_of_the_chart_and_of_the_margins() -> None:
    summary = service()
    data = asyncio.run(summary.summary(summary.filters())).summary

    assert [point.month.month for point in data.monthly] == list(range(1, 13))
    november, december = data.monthly[10], data.monthly[11]
    assert (november.closing_stock, november.cost_of_sales) == (Decimal(1000), Decimal(330))
    assert (december.closing_stock, december.cost_of_sales) == (Decimal(1200), Decimal(0))
    assert data.monthly[0].closing_stock is None
    assert data.month == date(2026, 12, 1)


def test_a_closed_month_reads_its_close_and_the_whole_year_for_the_chart() -> None:
    source = FakeSummarySource()
    summary = service(source)
    data = asyncio.run(summary.summary(summary.filters(month=11))).summary

    assert (data.filters.since, data.filters.until) == (date(2026, 11, 1), date(2026, 11, 30))
    assert data.stock is not None and data.stock.cutoff == date(2026, 11, 30)
    assert data.month_sales.sales == Decimal(400)  # November's row of the year
    assert ("payables", date(2026, 11, 30)) in source.asked
    assert ("closes", data.filters, date(2026, 1, 1), TODAY) in source.asked
    assert len(data.monthly) == 12


def test_the_net_capital_is_national_only() -> None:
    summary = service()

    by_center = asyncio.run(summary.summary(summary.filters(co="1"))).summary
    by_channel = asyncio.run(summary.summary(summary.filters(channel="RESTAURANTES"))).summary

    assert by_center.filters.co == "001" and by_center.net_capital is None
    assert by_channel.net_capital is None
    # The payables stay national, whatever the filters.
    assert by_center.payables is not None and by_center.payables.value == Decimal(1500)


def test_slow_payables_leave_the_page_with_a_warning() -> None:
    summary = service(FakeSummarySource(payables_seconds=1.0), deadline=0.2, payables_grace=0.05)

    result = asyncio.run(summary.summary(summary.filters()))

    assert result.summary.payables is None and result.summary.net_capital is None
    assert result.summary.payment_days is None
    assert "recarga" in result.warnings[0]


def test_failed_payables_leave_the_page_with_a_warning() -> None:
    summary = service(FakeSummarySource(payables_fail=True))

    result = asyncio.run(summary.summary(summary.filters()))

    assert result.summary.payables is None
    assert "No se pudieron" in result.warnings[0]


@pytest.mark.parametrize(("year", "month"), [(2027, None), (1999, None), (2026, 13)])
def test_wrong_periods_are_refused(year, month) -> None:
    with pytest.raises(InvalidInputError):
        service().filters(year=year, month=month)
