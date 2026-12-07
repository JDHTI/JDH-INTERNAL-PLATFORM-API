"""What the purchases views need from the outside."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Protocol

from app.modules.purchases.domain.entities import (
    EntryGroup,
    EntryLead,
    PendingLine,
    PurchaseFilters,
)


class PurchaseSource(Protocol):
    """The pending orders and the entries, from the warehouse."""

    async def pending_lines(self) -> tuple[list[PendingLine], datetime]:
        """Every pending order line, and when they were read."""
        ...

    async def recent_leads(self, since: date, until: date) -> list[EntryLead]:
        """The entry lines of some days with the days their order took."""
        ...

    async def entry_groups(
        self, filters: PurchaseFilters, since: date, until: date, by: str
    ) -> list[EntryGroup]:
        """The entries and returns of some days by a dimension."""
        ...

    async def entry_totals(self, filters: PurchaseFilters, since: date, until: date) -> EntryGroup:
        """The entries and returns of some days, all together."""
        ...

    async def entries_until(self) -> date | None:
        """The last day with entries."""
        ...

    async def labels(self, by: str) -> Mapping[str, str]:
        """The names of the operation centers (``co``) or warehouses (``bodega``) by code."""
        ...


class AgreedLeadTimes(Protocol):
    """The suppliers' delivery days the area agreed, by operation center and NIT."""

    async def agreed(self) -> Mapping[tuple[str, str], int]:
        """Days by (operation center, NIT); a pair without days is left out."""
        ...
