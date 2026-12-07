"""What Ventas y márgenes needs from the outside."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol

from app.modules.sales.domain.entities import (
    DailySale,
    GroupRow,
    MonthLoad,
    PeriodRow,
    SalesFilters,
    SalesWarehouse,
    Totals,
)


class SalesSource(Protocol):
    """The sales of the warehouse, summed for the copy."""

    async def daily(self, since: date, until: date) -> list[DailySale]:
        """The sales of some days by day, warehouse, reference, channel and discount flag."""
        ...

    async def warehouses(self) -> list[SalesWarehouse]:
        """Every warehouse with its operation center and segment."""
        ...

    async def centers(self) -> list[tuple[str, str]]:
        """The operation centers' codes and names."""
        ...


class SalesRepository(Protocol):
    """The copy of the sales and what the view reads of it."""

    async def replace_month(
        self, month: date, rows: Sequence[DailySale], now: datetime
    ) -> MonthLoad:
        """Store a month in place of its previous copy, in one transaction."""
        ...

    async def replace_references(
        self, warehouses: Sequence[SalesWarehouse], centers: Sequence[tuple[str, str]]
    ) -> None:
        """Store the warehouses and the operation centers in place of the previous ones."""
        ...

    async def loads(self) -> list[MonthLoad]:
        """The months copied, oldest first."""
        ...

    async def totals(self, filters: SalesFilters) -> Totals:
        """The sale, cost and quantity of the filters."""
        ...

    async def periods(self, filters: SalesFilters, grain: str) -> list[PeriodRow]:
        """The sale by day, month or year, in order."""
        ...

    async def groups(
        self, filters: SalesFilters, by: str, sort: str, descending: bool, limit: int, offset: int
    ) -> tuple[list[GroupRow], int]:
        """A page of a breakdown and the number of its rows."""
        ...
