"""Test doubles of Resumen 360: its own reads, and the other views' services with their fakes."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

from app.core.errors import DependencyUnavailableError
from app.modules.purchases.application.service import PurchasesService
from app.modules.sales.application.service import SalesService
from app.modules.summary360.application.service import Summary360Service
from app.modules.summary360.domain.entities import Payables, StockClose, SummaryFilters
from tests.modules.purchases.fakes import FakeLeadTimes, FakePurchaseSource
from tests.modules.sales.fakes import NOW, FakeSalesRepository, FakeSalesSource

TODAY = date(2026, 12, 7)


class FakeSummarySource:
    """Two cuts (November's close and December's open cut) and the payables."""

    def __init__(self, payables_seconds: float = 0, payables_fail: bool = False) -> None:
        self.payables_seconds = payables_seconds
        self.payables_fail = payables_fail
        self.asked: list[tuple] = []

    async def closes(self, filters: SummaryFilters, since: date, until: date):
        self.asked.append(("closes", filters, since, until))
        return [
            StockClose(date(2026, 11, 1), date(2026, 11, 30), Decimal(1000), Decimal(900)),
            StockClose(date(2026, 12, 1), date(2026, 12, 7), Decimal(1200), Decimal(1100)),
        ]

    async def payables(self, cutoff: date):
        self.asked.append(("payables", cutoff))
        if self.payables_seconds:
            await asyncio.sleep(self.payables_seconds)
        if self.payables_fail:
            raise DependencyUnavailableError("down")
        return Payables(cutoff, Decimal(1500))

    async def purchases_with_tax(self, since: date, until: date):
        self.asked.append(("purchases", since, until))
        return Decimal(3410)


def service(source: FakeSummarySource | None = None, **kwargs) -> Summary360Service:
    sales = SalesService(
        FakeSalesRepository(loaded=[date(2026, 11, 1)]),
        FakeSalesSource(),
        today=lambda: TODAY,
        start_date=date(2026, 1, 1),
        clock=lambda: NOW,
    )
    purchases = PurchasesService(FakePurchaseSource(), FakeLeadTimes(), today=lambda: TODAY)
    return Summary360Service(
        source or FakeSummarySource(), sales, purchases, today=lambda: TODAY, **kwargs
    )
