"""Test doubles of Ventas y márgenes."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from app.modules.sales.domain.entities import (
    DailySale,
    GroupRow,
    MonthLoad,
    PeriodRow,
    SalesFilters,
    SalesWarehouse,
    Totals,
)

TODAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def sale(day: date, sales: str = "100", cost: str = "80", discount: bool = False) -> DailySale:
    return DailySale(
        day,
        "001",
        "MDE1",
        "p1",
        "RESTAURANTES",
        discount,
        Decimal(sales),
        Decimal(cost),
        Decimal(1),
        1,
    )


class FakeSalesSource:
    def __init__(self) -> None:
        self.asked: list[tuple[date, date]] = []

    async def daily(self, since: date, until: date):
        self.asked.append((since, until))
        return [sale(since), sale(since, "-5", "0", discount=True)]

    async def warehouses(self):
        return [SalesWarehouse("MDE1", "PRINCIPAL MEDELLIN", "001", "bp")]

    async def centers(self):
        return [("001", "ANTIOQUIA")]


class FakeSalesRepository:
    def __init__(self, loaded: list[date] | None = None) -> None:
        self.months = {
            month: MonthLoad(month, 1, Decimal(1), Decimal(1), NOW) for month in loaded or []
        }
        self.references: tuple = ()
        self.asked: list[tuple] = []
        self.rows = [
            GroupRow("001", "ANTIOQUIA", Totals(Decimal(300), Decimal(240))),
            GroupRow(None, None, Totals(Decimal(100), Decimal(90))),
        ]

    async def replace_month(self, month, rows, now):
        load = MonthLoad(
            month,
            len(rows),
            sum(r.sales for r in rows if not r.discount),
            sum(r.cost for r in rows if not r.discount),
            now,
        )
        self.months[month] = load
        return load

    async def replace_references(self, warehouses, centers):
        self.references = (list(warehouses), list(centers))

    async def loads(self):
        return [self.months[month] for month in sorted(self.months)]

    async def totals(self, filters: SalesFilters):
        self.asked.append(("totals", filters))
        return Totals(Decimal(400), Decimal(330), Decimal(4), 4)

    async def periods(self, filters: SalesFilters, grain: str):
        self.asked.append(("periods", filters, grain))
        return [PeriodRow("2026-11", Totals(Decimal(400), Decimal(330)))]

    async def groups(self, filters, by, sort, descending, limit, offset):
        self.asked.append(("groups", filters, by, sort, descending, limit, offset))
        return list(self.rows), 2
