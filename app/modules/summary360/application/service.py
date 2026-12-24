"""Resumen 360: the stock, the sales, the purchases and the payables of a period on one page.

The figures of the other views come from their services (the copy of Ventas y márgenes, ODC
pendientes and Compras ingresadas), so the page and those views always agree; the stock cuts,
the payables and the purchases with VAT come from this module's own reads.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.errors import DependencyUnavailableError
from app.core.periods import year_month
from app.modules.purchases.application.service import PurchasesService
from app.modules.sales.application.service import SalesService
from app.modules.summary360.domain.entities import (
    ZERO,
    MonthPoint,
    Payables,
    SalesFigures,
    StockClose,
    Summary360,
    SummaryFilters,
    days_of,
)
from app.modules.summary360.domain.ports import Summary360Source

DEADLINE_SECONDS = 25.0
# What the payables may still take at least once the rest is in, even past the deadline; after
# that the page goes without them and says so.
PAYABLES_GRACE_SECONDS = 2.0


@dataclass(frozen=True)
class Result:
    summary: Summary360
    warnings: list[str] = field(default_factory=list)


def _text(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _figures(totals: Any) -> SalesFigures:
    return SalesFigures(sales=totals.sales, cost=totals.cost)


class Summary360Service:
    """Reads everything at once and gives up before the proxy cuts the request."""

    def __init__(
        self,
        source: Summary360Source,
        sales: SalesService,
        purchases: PurchasesService,
        today: Callable[[], date],
        deadline: float = DEADLINE_SECONDS,
        payables_grace: float = PAYABLES_GRACE_SECONDS,
    ) -> None:
        self.source = source
        self.sales = sales
        self.purchases = purchases
        self.today = today
        self.deadline = deadline
        self.payables_grace = payables_grace

    def filters(
        self,
        *,
        year: int | None = None,
        month: int | None = None,
        co: str | None = None,
        category: str | None = None,
        subcategory: str | None = None,
        line: str | None = None,
        manufacturer: str | None = None,
        supplier: str | None = None,
        channel: str | None = None,
    ) -> SummaryFilters:
        """The period (this year by default) and the filters, trimmed.

        Raises:
            InvalidInputError: A year or month out of range.
        """

        today = self.today()
        chosen = today.year if year is None else year
        period = year_month(chosen, month, today)
        assert period is not None  # a year is always given
        co_text = _text(co)
        return SummaryFilters(
            since=period[0],
            until=period[1],
            year=chosen,
            month=month,
            co=co_text.zfill(3) if co_text and co_text.isdigit() else co_text,
            category=_text(category),
            subcategory=_text(subcategory),
            line=_text(line),
            manufacturer=_text(manufacturer),
            supplier=_text(supplier),
            channel=_text(channel),
        )

    def _sales_filters(self, filters: SummaryFilters, *, whole_year: bool):
        return self.sales.filters(
            year=filters.year,
            month=None if whole_year else filters.month,
            co=filters.co,
            category=filters.category,
            subcategory=filters.subcategory,
            line=filters.line,
            manufacturer=filters.manufacturer,
            supplier=filters.supplier,
            channel=filters.channel,
        )

    def _purchase_filters(self, filters: SummaryFilters):
        return self.purchases.filters(
            co=filters.co,
            category=filters.category,
            subcategory=filters.subcategory,
            line=filters.line,
            manufacturer=filters.manufacturer,
            supplier=filters.supplier,
        )

    async def summary(self, filters: SummaryFilters) -> Result:
        """The page of the filters.

        Raises:
            DependencyUnavailableError: The warehouse failed or took longer than ``deadline``.
        """

        year_since = date(filters.year, 1, 1)
        year_until = min(date(filters.year, 12, 31), self.today())
        purchase_filters = self._purchase_filters(filters)
        period_sales = self.sales.summary(self._sales_filters(filters, whole_year=False), "mes")
        year_sales: Awaitable[Any] = (
            self.sales.summary(self._sales_filters(filters, whole_year=True), "mes")
            if filters.month is not None
            else asyncio.sleep(0, None)
        )
        # The payables read on their own: the slowest read must not sink the page.
        loop = asyncio.get_running_loop()
        started = loop.time()
        payables = asyncio.ensure_future(self.source.payables(filters.until))
        try:
            async with asyncio.timeout(self.deadline):
                (
                    period,
                    year,
                    closes,
                    pending,
                    received,
                    with_tax,
                ) = await asyncio.gather(
                    period_sales,
                    year_sales,
                    self.source.closes(filters, year_since, year_until),
                    self.purchases.pending(purchase_filters, "proveedor"),
                    self.purchases.received(
                        purchase_filters, filters.since, filters.until, "origen"
                    ),
                    self.source.purchases_with_tax(filters.since, filters.until),
                )
        except TimeoutError as exc:
            payables.cancel()
            raise DependencyUnavailableError(
                "El DWH está tardando en responder el resumen; intenta de nuevo en un momento"
            ) from exc
        warnings: list[str] = []
        owed: Payables | None
        # They may use what is left of the deadline (at least a short grace); the read goes on in
        # the source and fills its cache for the next request.
        left = max(self.deadline - (loop.time() - started), self.payables_grace)
        try:
            owed = await asyncio.wait_for(asyncio.shield(payables), left)
        except TimeoutError:
            owed = None
            warnings.append(
                "Las cuentas por pagar se están calculando en el DWH; recarga en un momento."
            )
        except DependencyUnavailableError:
            owed = None
            warnings.append("No se pudieron leer las cuentas por pagar del DWH.")
        summary = self._build(
            filters, period, year or period, closes, pending, received, with_tax, owed
        )
        return Result(summary, warnings)

    def _build(
        self,
        filters: SummaryFilters,
        period: Any,
        year: Any,
        closes: list[StockClose],
        pending: Any,
        received: Any,
        with_tax: Decimal,
        owed: Payables | None,
    ) -> Summary360:
        days = (filters.until - filters.since).days + 1
        by_month = {close.month: close for close in closes}
        month = filters.until.replace(day=1)
        stock = by_month.get(month)
        sales = _figures(period.totals)
        costs = {row.period: row.totals for row in year.periods}
        month_totals = costs.get(month.strftime("%Y-%m"))
        monthly = []
        current = date(filters.year, 1, 1)
        last = min(date(filters.year, 12, 1), self.today().replace(day=1))
        while current <= last:
            close = by_month.get(current)
            totals = costs.get(current.strftime("%Y-%m"))
            monthly.append(
                MonthPoint(
                    current,
                    close.total if close else None,
                    totals.cost if totals else ZERO,
                )
            )
            current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
        total = pending.total
        return Summary360(
            filters=filters,
            days=days,
            stock=stock,
            inventory_days=days_of(stock.sellable, sales.cost, days) if stock else None,
            pending_value=total.value,
            pending_lines=total.lines,
            pending_old_value=total.old_value,
            pending_read_at=pending.read_at,
            payables=owed,
            payment_days=days_of(owed.value, with_tax, days) if owed else None,
            purchases_net=received.total.net,
            purchases_imports=received.total.imports,
            sales=sales,
            month=month,
            month_sales=_figures(month_totals) if month_totals else SalesFigures(),
            monthly=monthly,
        )


__all__ = ["Result", "Summary360Service"]
