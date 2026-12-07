"""What Inventarios needs from the outside."""

from __future__ import annotations

from collections.abc import Container
from datetime import date, datetime
from typing import Protocol

from app.modules.inventory.domain.entities import (
    GroupTotals,
    InventoryFilters,
    ItemPage,
    Options,
    Window,
)


class InventorySource(Protocol):
    """Today's stock and the sales of a window, from the warehouse."""

    async def groups(self, filters: InventoryFilters, window: Window, by: str) -> list[GroupTotals]:
        """The sums of each row of a breakdown (``co``, ``bodega``, ``categoria``...), named."""
        ...

    async def items(
        self,
        filters: InventoryFilters,
        window: Window,
        *,
        by_warehouse: bool,
        status: str | None,
        search: str | None,
        sort: str,
        descending: bool,
        offset: int,
        limit: int,
    ) -> ItemPage:
        """A page of references of the operation centers, or of the warehouses."""
        ...

    async def options(self) -> Options:
        """The values the filters offer."""
        ...

    async def stock_taken_at(self) -> datetime | None:
        """When the stock photo was taken (``None`` when unknown)."""
        ...


class Calendar(Protocol):
    """Local dates and Colombia's public holidays."""

    def today(self) -> date:
        """Today in Bogotá."""
        ...

    def holidays(self, start: date, end: date) -> Container[date]:
        """The holidays that may fall between two days."""
        ...
