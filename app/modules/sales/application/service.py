"""Ventas y márgenes: the daily copy of the sales and the view over it."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from app.core.errors import InvalidInputError
from app.core.periods import year_month
from app.modules.inventory.domain.entities import SEGMENTS
from app.modules.sales.domain.entities import (
    DIMENSIONS,
    GRAINS,
    GROUP_SORTS,
    GroupRow,
    MonthLoad,
    PeriodRow,
    SalesFilters,
    Totals,
    month_end,
    month_start,
    months_to_load,
)
from app.modules.sales.domain.ports import SalesRepository, SalesSource
from app.modules.supplier_service_level.domain.entities import normalize_co

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 500
MAX_WAREHOUSES = 100
# A breakdown's rows without a value.
WITHOUT_VALUE = {
    "categoria": "Sin categoría",
    "subcategoria": "Sin subcategoría",
    "linea": "Sin línea",
    "fabricante": "Sin fabricante",
    "proveedor": "Sin proveedor",
    "canal": "Sin canal",
    "referencia": "Sin referencia",
    "bodega": "Sin bodega",
}
DISCOUNTS_INCLUDED = "incluir"
DISCOUNTS_EXCLUDED = "excluir"


@dataclass(frozen=True)
class SyncReport:
    """What a run of the copy did."""

    months: list[MonthLoad]
    missing: list[date]


@dataclass(frozen=True)
class SalesSummary:
    """The cards and the series of the view."""

    filters: SalesFilters
    grain: str
    totals: Totals
    periods: list[PeriodRow]
    copied_until: date | None
    missing_months: list[date]


@dataclass(frozen=True)
class SalesBreakdown:
    """A page of a breakdown with the total of the filters."""

    filters: SalesFilters
    by: str
    rows: list[GroupRow]
    count: int
    total: Totals


def _text(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


class SalesService:
    """Copies the sales by day and answers the view from the copy."""

    def __init__(
        self,
        repository: SalesRepository,
        source: SalesSource,
        today: Callable[[], date],
        start_date: date,
        months_per_run: int = 6,
        max_range_days: int = 1100,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            repository (SalesRepository): The copy.
            source (SalesSource): The warehouse.
            today (Callable[[], date]): Today in Bogotá.
            start_date (date): The first month copied.
            months_per_run (int): Missing months a run copies besides this one and the last.
            max_range_days (int): The longest range the view reads.
            clock (Callable[[], datetime]): Now, for the loads.
        """

        self.repository = repository
        self.source = source
        self.today = today
        self.start_date = start_date
        self.months_per_run = months_per_run
        self.max_range_days = max_range_days
        self.clock = clock

    # --- the copy ---

    async def sync(self) -> SyncReport:
        """Copy this month, the last one and the oldest missing months; the warehouses too."""

        await self.repository.replace_references(
            await self.source.warehouses(), await self.source.centers()
        )
        loaded = {load.month for load in await self.repository.loads()}
        today = self.today()
        months = months_to_load(today, loaded, self.start_date, self.months_per_run)
        done = []
        for month in months:
            until = min(month_end(month), today)
            rows = await self.source.daily(month, until)
            done.append(await self.repository.replace_month(month, rows, self.clock()))
            logger.info("Sales of %s copied: %s rows", month.isoformat(), len(rows))
        loaded |= {load.month for load in done}
        return SyncReport(done, self._missing(loaded, today))

    async def refresh(self) -> dict[str, object]:
        """The job's run: :meth:`sync`, told as the job log keeps it."""

        report = await self.sync()
        return {
            "months": [
                {"month": load.month.isoformat(), "rows": load.rows, "sales": str(load.sales)}
                for load in report.months
            ],
            "missing": len(report.missing),
        }

    def _missing(self, loaded: set[date], today: date) -> list[date]:
        missing = []
        month = month_start(self.start_date)
        while month <= month_start(today):
            if month not in loaded:
                missing.append(month)
            month = month_end(month) + timedelta(days=1)
        return missing

    async def status(self) -> SyncReport:
        """The months copied and the ones missing."""

        loads = await self.repository.loads()
        return SyncReport(loads, self._missing({load.month for load in loads}, self.today()))

    # --- the view ---

    def filters(
        self,
        *,
        since: date | None = None,
        until: date | None = None,
        co: str | None = None,
        segments: Iterable[str] | None = None,
        warehouses: Iterable[str] | None = None,
        category: str | None = None,
        subcategory: str | None = None,
        line: str | None = None,
        manufacturer: str | None = None,
        supplier: str | None = None,
        channel: str | None = None,
        reference: str | None = None,
        discounts: str | None = None,
        year: int | None = None,
        month: int | None = None,
    ) -> SalesFilters:
        """Checked filters; by default from January of this year to today, every warehouse,
        without the commercial discounts. A ``year`` (or one ``month`` of it, the screen's lists
        since 2026-12-23) wins over ``since`` and ``until``.

        Raises:
            InvalidInputError: A range backwards, too long or before the copy, a year or month
                out of range, an unknown segment, too many warehouses or an unknown discount
                choice.
        """

        today = self.today()
        period = year_month(year, month, today)
        if period is not None:
            since, until = period
        first = since or date(today.year, 1, 1)
        last = min(until or today, today)
        if last < first:
            raise InvalidInputError("«Hasta» va después de «Desde»")
        if (last - first).days + 1 > self.max_range_days:
            raise InvalidInputError(f"Se consultan a lo sumo {self.max_range_days} días")
        first = max(first, month_start(self.start_date))
        chosen = tuple(
            dict.fromkeys(item.strip().lower() for item in (segments or ()) if item.strip())
        )
        unknown = [item for item in chosen if item not in SEGMENTS]
        if unknown:
            raise InvalidInputError(f"Segmento de bodega desconocido: {', '.join(unknown)}")
        singles = tuple(
            sorted(dict.fromkeys(item.strip() for item in (warehouses or ()) if item.strip()))
        )
        if len(singles) > MAX_WAREHOUSES:
            raise InvalidInputError(f"Se eligen a lo sumo {MAX_WAREHOUSES} bodegas")
        choice = (discounts or DISCOUNTS_EXCLUDED).strip().lower()
        if choice not in (DISCOUNTS_INCLUDED, DISCOUNTS_EXCLUDED):
            raise InvalidInputError("Los descuentos comerciales se «incluir» o «excluir»")
        picked = tuple(item for item in SEGMENTS if item in chosen)
        if len(picked) == len(SEGMENTS):
            # Every segment is every warehouse: no filter, so the lines without a warehouse
            # (some of 2024) count too.
            picked = ()
        return SalesFilters(
            since=first,
            until=last,
            co=normalize_co(_text(co)),
            segments=picked,
            warehouses=singles,
            category=_text(category),
            subcategory=_text(subcategory),
            line=_text(line),
            manufacturer=_text(manufacturer),
            supplier=_text(supplier),
            channel=_text(channel),
            reference=_text(reference),
            include_discounts=choice == DISCOUNTS_INCLUDED,
        )

    async def summary(self, filters: SalesFilters, grain: str) -> SalesSummary:
        """The sale, cost and gross margin of the filters, and day by day, month by month or
        year by year.

        Raises:
            InvalidInputError: An unknown grain.
        """

        if grain not in GRAINS:
            raise InvalidInputError(f"Agrupación desconocida: {grain}")
        totals = await self.repository.totals(filters)
        periods = await self.repository.periods(filters, grain)
        loads = await self.repository.loads()
        copied = max((load.loaded_at for load in loads), default=None)
        missing = [
            month
            for month in self._missing({load.month for load in loads}, self.today())
            if month_start(filters.since) <= month <= filters.until
        ]
        return SalesSummary(
            filters,
            grain,
            totals,
            periods,
            copied.date() if copied else None,
            missing,
        )

    async def breakdown(
        self,
        filters: SalesFilters,
        by: str,
        *,
        sort: str = "sales",
        order: str = "desc",
        page: int = 1,
        size: int = 50,
    ) -> SalesBreakdown:
        """A page of a breakdown, with each row's share of the sale.

        Raises:
            InvalidInputError: An unknown dimension or sort, or a page out of range.
        """

        if by not in DIMENSIONS:
            raise InvalidInputError(f"Desglose desconocido: {by}")
        if sort not in GROUP_SORTS:
            raise InvalidInputError(f"Orden desconocido: {sort}")
        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página desde 1 y tamaño de 1 a {MAX_PAGE_SIZE}")
        rows, count = await self.repository.groups(
            filters, by, sort, order != "asc", size, (page - 1) * size
        )
        total = await self.repository.totals(filters)
        named = []
        for row in rows:
            name = row.name
            if row.key is None:
                name = WITHOUT_VALUE.get(by, name)
            share = row.totals.sales / total.sales if total.sales else None
            named.append(replace(row, name=name, share=share))
        return SalesBreakdown(filters, by, named, count, total)


__all__ = [
    "DISCOUNTS_EXCLUDED",
    "DISCOUNTS_INCLUDED",
    "MAX_PAGE_SIZE",
    "SalesBreakdown",
    "SalesService",
    "SalesSummary",
    "SyncReport",
]
