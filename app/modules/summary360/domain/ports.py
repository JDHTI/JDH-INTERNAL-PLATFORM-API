"""What Resumen 360 reads from the warehouse beyond the other views' services."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Protocol

from app.modules.summary360.domain.entities import Payables, StockClose, SummaryFilters


class Summary360Source(Protocol):
    async def closes(self, filters: SummaryFilters, since: date, until: date) -> list[StockClose]:
        """The stock at the last cut of each month between the days, total and sellable."""
        ...

    async def payables(self, cutoff: date) -> Payables:
        """What is owed to suppliers (accounts 2205 and 2210) at the end of ``cutoff``."""
        ...

    async def purchases_with_tax(self, since: date, until: date) -> Decimal:
        """The national purchases and the imported goods with VAT, net of returns."""
        ...
