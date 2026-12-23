"""ODC pendientes and Compras ingresadas: the pending orders grouped in memory (some 5 400
lines) and the entries grouped in the warehouse."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import TypeVar

from app.core.errors import DependencyUnavailableError, InvalidInputError
from app.core.periods import year_month
from app.modules.purchases.domain.entities import (
    AGE_BUCKETS,
    BY_CO,
    BY_MONTH,
    BY_ORDER,
    BY_ORIGIN,
    BY_REASON,
    BY_WAREHOUSE,
    ENTRY_DIMENSIONS,
    OLD_AFTER_DAYS,
    ORIGINS,
    PENDING_DIMENSIONS,
    PENDING_SORTS,
    ZERO,
    Bucket,
    EntryGroup,
    EntryLead,
    PendingGroup,
    PendingLine,
    PurchaseFilters,
    bucket_of,
    group_key,
    matches,
)
from app.modules.purchases.domain.ports import AgreedLeadTimes, PurchaseSource
from app.modules.supplier_service_level.domain.entities import normalize_co, normalize_nit

MAX_PAGE_SIZE = 200
REAL_LEAD_DAYS = 90
MAX_MONTHS = 24
# Seconds a summary of the purchases received may take in all, under the proxy's 30 s.
DEADLINE_SECONDS = 25.0
_STARTS = {label: first for label, first, _ in AGE_BUCKETS}
T = TypeVar("T")


@dataclass(frozen=True)
class PendingSummary:
    """The pending orders: buckets by age, the rows of a dimension and the total."""

    read_at: datetime
    by: str
    buckets: list[Bucket]
    rows: list[PendingGroup]
    total: PendingGroup


@dataclass(frozen=True)
class PendingPage:
    """A page of pending lines."""

    read_at: datetime
    items: list[PendingLine]
    total: int


@dataclass(frozen=True)
class EntrySummary:
    """The purchases received of some months by a dimension, with the total."""

    since: date
    until: date
    data_until: date | None
    by: str
    rows: list[EntryGroup]
    total: EntryGroup


def _text(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _day(value: str | None, name: str, *, last: bool) -> date | None:
    """A day ``AAAA-MM-DD``, or a month ``AAAA-MM`` as its first day (its last with ``last``)."""

    text = _text(value)
    if text is None:
        return None
    try:
        parts = [int(part) for part in text.split("-")]
        if len(parts) == 3:
            return date(*parts)
        if len(parts) == 2:
            first = date(parts[0], parts[1], 1)
            return _month_end(first) if last else first
    except ValueError as exc:
        raise InvalidInputError(f"{name} es un día AAAA-MM-DD o un mes AAAA-MM") from exc
    raise InvalidInputError(f"{name} es un día AAAA-MM-DD o un mes AAAA-MM")


def _month_end(first: date) -> date:
    following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    return following - timedelta(days=1)


def _weighted(pairs: Iterable[tuple[Decimal, Decimal]]) -> Decimal | None:
    """The average of the values weighted by the weights; ``None`` without weight."""

    total = weight = ZERO
    for value, share in pairs:
        total += value * share
        weight += share
    return total / weight if weight > ZERO else None


def _search(line: PendingLine, term: str) -> bool:
    term = term.lower()
    fields = (
        line.document,
        line.product.sku,
        line.product.description,
        line.product.supplier_code,
        line.product.supplier,
        line.nit,
        line.nit_name,
    )
    return any(term in field.lower() for field in fields if field)


class PurchasesService:
    """Reads the purchases live from the warehouse; it keeps nothing."""

    def __init__(
        self,
        source: PurchaseSource,
        lead_times: AgreedLeadTimes,
        today: Callable[[], date],
        real_lead_days: int = REAL_LEAD_DAYS,
        max_months: int = MAX_MONTHS,
        deadline: float = DEADLINE_SECONDS,
    ) -> None:
        """Create the service.

        Args:
            source (PurchaseSource): The warehouse reads.
            lead_times (AgreedLeadTimes): The agreed delivery days.
            today (Callable[[], date]): Today in Bogotá.
            real_lead_days (int): Days of entries the real lead time is measured on.
            max_months (int): The longest range of the purchases received.
            deadline (float): Seconds a summary of the purchases received may take in all.
        """

        self.source = source
        self.lead_times = lead_times
        self.today = today
        self.real_lead_days = real_lead_days
        self.max_months = max_months
        self.deadline = deadline

    def filters(
        self,
        *,
        co: str | None = None,
        category: str | None = None,
        subcategory: str | None = None,
        line: str | None = None,
        manufacturer: str | None = None,
        supplier: str | None = None,
        nit: str | None = None,
        warehouse: str | None = None,
        document: str | None = None,
        search: str | None = None,
        year: int | None = None,
        month: int | None = None,
        origin: str | None = None,
        reason: str | None = None,
    ) -> PurchaseFilters:
        """The filters trimmed; the C.O. and the NIT as the warehouse writes them. ``year`` and
        ``month`` narrow the pending orders by the day they were placed (none: every order);
        ``origin`` and ``reason`` narrow the purchases received.

        Raises:
            InvalidInputError: A year or month out of range, or an unknown origin.
        """

        ordered = year_month(year, month, self.today())
        chosen = _text(origin)
        if chosen is not None and chosen not in ORIGINS:
            raise InvalidInputError(f"Origen desconocido: {chosen}")
        return PurchaseFilters(
            co=normalize_co(_text(co)),
            category=_text(category),
            subcategory=_text(subcategory),
            line=_text(line),
            manufacturer=_text(manufacturer),
            supplier=_text(supplier),
            nit=normalize_nit(_text(nit)),
            warehouse=_text(warehouse),
            document=_text(document),
            search=_text(search),
            origin=chosen,
            reason=_text(reason),
            ordered_since=ordered[0] if ordered else None,
            ordered_until=ordered[1] if ordered else None,
        )

    # --- ODC pendientes ---

    async def _in_time(self, read: Awaitable[T]) -> T:
        """The read, or 503 after ``deadline`` seconds, before the proxy cuts the request. The
        source's reads keep going and fill its cache for the retry."""

        try:
            async with asyncio.timeout(self.deadline):
                return await read
        except TimeoutError as exc:
            raise DependencyUnavailableError(
                "El DWH está tardando en responder las compras; intenta de nuevo en un momento"
            ) from exc

    def _placed(self, line: PendingLine, filters: PurchaseFilters) -> bool:
        if filters.ordered_since is None or filters.ordered_until is None:
            return True
        return (
            line.order_date is not None
            and filters.ordered_since <= line.order_date <= filters.ordered_until
        )

    async def _pending(self, filters: PurchaseFilters) -> tuple[list[PendingLine], datetime]:
        lines, read_at = await self._in_time(self.source.pending_lines())
        found = [
            line
            for line in lines
            if self._placed(line, filters)
            and (filters.co is None or line.co == filters.co)
            and (filters.nit is None or line.nit == filters.nit)
            and (filters.warehouse is None or line.warehouse == filters.warehouse)
            and (filters.document is None or line.document == filters.document)
            and matches(line.product, filters)
            and (filters.search is None or _search(line, filters.search))
        ]
        return found, read_at

    def _real_leads(self, leads: list[EntryLead], filters: PurchaseFilters) -> list[EntryLead]:
        return [
            lead
            for lead in leads
            if (filters.co is None or lead.co == filters.co)
            and (filters.nit is None or lead.nit == filters.nit)
            and (filters.warehouse is None or lead.warehouse == filters.warehouse)
            and (filters.document is None or lead.document == filters.document)
            and matches(lead.product, filters)
        ]

    def _group(
        self,
        key: str | None,
        name: str | None,
        lines: list[PendingLine],
        agreed: Mapping[tuple[str, str], int],
        real: list[EntryLead],
    ) -> PendingGroup:
        oldest = max(lines, key=lambda line: line.days, default=None)
        return PendingGroup(
            key=key,
            name=name,
            value=sum((line.value for line in lines), ZERO),
            value_with_tax=sum((line.value_with_tax for line in lines), ZERO),
            orders=len({(line.co, line.document) for line in lines}),
            lines=len(lines),
            old_value=sum((line.value for line in lines if line.days > OLD_AFTER_DAYS), ZERO),
            oldest_order_date=oldest.order_date if oldest else None,
            oldest_days=oldest.days if oldest else None,
            agreed_lead_days=_weighted(
                (Decimal(agreed[(line.co, line.nit)]), line.value)
                for line in lines
                if line.nit is not None and (line.co, line.nit) in agreed
            ),
            real_lead_days=_weighted((Decimal(lead.days), Decimal(1)) for lead in real),
        )

    async def pending(self, filters: PurchaseFilters, by: str) -> PendingSummary:
        """The pending orders by age and by a dimension, largest value first.

        Raises:
            InvalidInputError: An unknown dimension.
        """

        if by not in PENDING_DIMENSIONS:
            raise InvalidInputError(f"Desglose desconocido: {by}")
        until = self.today() - timedelta(days=1)
        since = until - timedelta(days=self.real_lead_days - 1)
        # The three reads run together under one deadline (they ran one after another and took
        # 34 s on 2026-12-23, past the proxy's cut).
        (lines, read_at), agreed, recent = await self._in_time(
            asyncio.gather(
                self._pending(filters),
                self.lead_times.agreed(),
                self.source.recent_leads(since, until),
            )
        )
        real = self._real_leads(recent, filters)
        total_value = sum((line.value for line in lines), ZERO)
        buckets = []
        for label, first, last in AGE_BUCKETS:
            inside = [line for line in lines if line.bucket == label]
            value = sum((line.value for line in inside), ZERO)
            buckets.append(
                Bucket(
                    label,
                    first,
                    last,
                    value,
                    len(inside),
                    value / total_value if total_value > ZERO else None,
                )
            )
        grouped: dict[str | None, tuple[str | None, list[PendingLine]]] = {}
        for line in lines:
            key, name = group_key(
                by,
                co=line.co,
                warehouse=line.warehouse,
                product=line.product,
                nit=line.nit,
                nit_name=line.nit_name,
                document=line.document,
            )
            grouped.setdefault(key, (name, []))[1].append(line)
        labels = await self.source.labels(by)
        grouped = {
            key: (labels.get(key or "", name) if labels else name, items)
            for key, (name, items) in grouped.items()
        }
        leads: dict[str | None, list[EntryLead]] = {}
        if by != BY_ORDER:
            for lead in real:
                key, _ = group_key(
                    by,
                    co=lead.co,
                    warehouse=lead.warehouse,
                    product=lead.product,
                    nit=lead.nit,
                    document=lead.document,
                )
                leads.setdefault(key, []).append(lead)
        rows = [
            self._group(key, name, items, agreed, leads.get(key, []))
            for key, (name, items) in grouped.items()
        ]
        rows.sort(key=lambda row: (-row.value, row.key or ""))
        total = self._group(None, "Total", lines, agreed, real)
        return PendingSummary(read_at, by, buckets, rows, total)

    async def pending_lines(
        self,
        filters: PurchaseFilters,
        *,
        bucket: str | None = None,
        sort: str = "value",
        order: str = "desc",
        page: int = 1,
        size: int = 50,
    ) -> PendingPage:
        """A page of pending lines, oldest or largest first.

        Raises:
            InvalidInputError: An unknown bucket or sort, or a page out of range.
        """

        if bucket is not None and bucket not in _STARTS:
            raise InvalidInputError(f"Antigüedad desconocida: {bucket}")
        if sort not in PENDING_SORTS:
            raise InvalidInputError(f"Orden desconocido: {sort}")
        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página desde 1 y tamaño de 1 a {MAX_PAGE_SIZE}")
        lines, read_at = await self._pending(filters)
        if bucket is not None:
            lines = [line for line in lines if bucket_of(line.days) == bucket]
        keys: dict[str, Callable[[PendingLine], object]] = {
            "value": lambda line: line.value,
            "days": lambda line: line.days,
            "order_date": lambda line: line.order_date or date.min,
            "document": lambda line: line.document,
            "co": lambda line: line.co,
            "supplier": lambda line: line.product.supplier or "",
            "sku": lambda line: line.product.sku or "",
        }
        lines.sort(key=lambda line: (line.document, line.product.sku or ""))
        lines.sort(key=keys[sort], reverse=order != "asc")
        start = (page - 1) * size
        return PendingPage(read_at, lines[start : start + size], len(lines))

    async def pending_export(self, filters: PurchaseFilters) -> tuple[list[PendingLine], datetime]:
        """Every pending line of the filters, oldest first, for the spreadsheet."""

        lines, read_at = await self._pending(filters)
        lines.sort(key=lambda line: (-line.days, line.document, line.product.sku or ""))
        return lines, read_at

    # --- Compras ingresadas ---

    def months(
        self,
        since: str | None,
        until: str | None,
        *,
        year: int | None = None,
        month: int | None = None,
    ) -> tuple[date, date]:
        """The first and last day of a year or one of its months (``year``, ``month``: the
        screen's lists, 2026-12-23), which win over a range of days (``AAAA-MM-DD``) or of months
        (``AAAA-MM``, whole months). By default this year to today. The range spans at most
        ``max_months`` calendar months.

        Raises:
            InvalidInputError: A year, day or month out of shape, backwards or a range too long.
        """

        today = self.today()
        period = year_month(year, month, today)
        if period is not None:
            return period
        first = _day(since, "Desde", last=False) or date(today.year, 1, 1)
        last = _day(until, "Hasta", last=True) or today
        if last < first:
            raise InvalidInputError("«Hasta» va después de «Desde»")
        if first > today:
            raise InvalidInputError("«Desde» no puede ser después de hoy")
        span = (last.year - first.year) * 12 + last.month - first.month + 1
        if span > self.max_months:
            raise InvalidInputError(f"Se consultan a lo sumo {self.max_months} meses")
        return first, min(last, today)

    async def received(
        self, filters: PurchaseFilters, since: date, until: date, by: str
    ) -> EntrySummary:
        """The purchases received of some days by a dimension (months in order, the rest by net
        value) and the total. The reads run together and the answer gives up after ``deadline``
        seconds, before the proxy cuts it; the reads keep going and fill the cache for the retry.

        Raises:
            InvalidInputError: An unknown dimension.
            DependencyUnavailableError: The warehouse failed or took longer than ``deadline``.
        """

        if by not in ENTRY_DIMENSIONS:
            raise InvalidInputError(f"Desglose desconocido: {by}")
        try:
            async with asyncio.timeout(self.deadline):
                (rows, total), labels, data_until = await asyncio.gather(
                    self.source.entries(filters, since, until, by),
                    self.source.labels(by),
                    self.source.entries_until(),
                )
        except TimeoutError as exc:
            raise DependencyUnavailableError(
                "El DWH está tardando en responder las compras; intenta de nuevo en un momento"
            ) from exc
        if labels:
            rows = [replace(row, name=labels.get(row.key or "", row.name)) for row in rows]
        if by in (BY_MONTH, BY_CO, BY_WAREHOUSE):
            rows = sorted(rows, key=lambda row: row.key or "")
        elif by == BY_ORIGIN:
            order = {origin: index for index, origin in enumerate(ORIGINS)}
            rows = sorted(rows, key=lambda row: order.get(row.key or "", len(ORIGINS)))
        elif by == BY_REASON:
            # A reason of the import's costs or of the surcharges has no net: it goes by its value.
            rows = sorted(
                rows,
                key=lambda row: (
                    row.key is None,
                    -(row.net + row.import_costs + row.surcharges),
                    row.key or "",
                ),
            )
        else:
            rows = sorted(rows, key=lambda row: (row.key is None, -row.net, row.key or ""))
        return EntrySummary(since, until, data_until, by, rows, total)
