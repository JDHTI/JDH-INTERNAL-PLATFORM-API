"""The rules of Inventarios: the window, working days, days of inventory and each status."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import holidays

from app.modules.inventory.domain.entities import (
    STATUS_NO_SALES,
    STATUS_NORMAL,
    STATUS_OUT_OF_STOCK,
    STATUS_OVERSTOCK,
    days_of_inventory,
    item_status,
    sales_window,
    working_days,
)

COLOMBIA = frozenset(holidays.country_holidays("CO", years=range(2025, 2028)))


def test_working_days_are_monday_to_saturday_without_holidays() -> None:
    # November 2026: 30 days, 5 Sundays, two Monday holidays (2nd and 16th).
    assert working_days(date(2026, 11, 1), date(2026, 11, 30), COLOMBIA) == 23
    # October 2026: 5 Sundays and the 12th.
    assert working_days(date(2026, 10, 1), date(2026, 10, 31), COLOMBIA) == 26
    assert working_days(date(2026, 12, 6), date(2026, 12, 6), COLOMBIA) == 0  # a Sunday


def test_the_window_is_the_whole_days_before_today() -> None:
    window = sales_window(date(2026, 12, 7), 90, COLOMBIA)

    assert (window.since, window.until) == (date(2026, 9, 8), date(2026, 12, 6))
    assert window.calendar_days == 90
    assert window.working_days == 74
    assert window.days("habiles") == 74 and window.days("calendario") == 90


def test_days_of_inventory_need_sales_to_measure() -> None:
    assert round(days_of_inventory(Decimal(9871), Decimal(32214), 90)) == 28
    assert days_of_inventory(Decimal(10), Decimal(0), 90) is None
    assert days_of_inventory(Decimal(-5), Decimal(10), 90) == 0


def test_each_status_in_its_order() -> None:
    def status(stock, qty, cost, sold, threshold=60):
        return item_status(
            Decimal(stock), Decimal(qty), Decimal(cost), Decimal(sold), 90, threshold
        )

    # Sold in the window and nothing left.
    assert status(0, 0, 100, 5) == STATUS_OUT_OF_STOCK
    assert status(0, -3, 100, 5) == STATUS_OUT_OF_STOCK
    # A service article sold at cost 0 with no stock is not out of stock.
    assert status(0, 0, 0, 5) == STATUS_NORMAL
    # Stock that sold no units.
    assert status(50, 10, 0, 0) == STATUS_NO_SALES
    # Sold units SIESA costed at 0: sold, but no days to measure.
    assert status(50, 10, 0, 4) == STATUS_NORMAL
    # 100 of stock against 100 sold at cost in 90 days: 90 days.
    assert status(100, 10, 100, 10) == STATUS_OVERSTOCK
    assert status(100, 10, 100, 10, threshold=91) == STATUS_NORMAL
    assert status(100, 10, 200, 10) == STATUS_NORMAL  # 45 days
