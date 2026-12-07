"""Inventarios: the operation centers' stock against their sales, and its references."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.core.errors import InvalidInputError
from app.modules.inventory.domain.entities import (
    DAY_BASES,
    ITEM_SORTS,
    SEGMENTS,
    STATUSES,
    ZERO,
    CenterRow,
    CenterTotals,
    InventoryFilters,
    ItemPage,
    Options,
    Window,
    days_of_inventory,
    sales_window,
)
from app.modules.inventory.domain.ports import Calendar, InventorySource

MAX_PAGE_SIZE = 200


@dataclass(frozen=True)
class Summary:
    """The table by operation center with its national total."""

    filters: InventoryFilters
    window: Window
    rows: list[CenterRow]
    total: CenterRow
    stock_taken_at: datetime | None


@dataclass(frozen=True)
class Items:
    """A page of references with the window it was measured on."""

    filters: InventoryFilters
    window: Window
    page: ItemPage


def _text(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def center_row(totals: CenterTotals, name: str | None, window: Window) -> CenterRow:
    """A center's row: its sums with the days of inventory in both bases."""

    return CenterRow(
        co=totals.co or None,
        name=name,
        stock_by_segment=dict(totals.stock_by_segment),
        stock=totals.stock,
        cost=totals.cost,
        days=days_of_inventory(totals.stock, totals.cost, window.calendar_days),
        working_days=days_of_inventory(totals.stock, totals.cost, window.working_days),
        references_with_stock=totals.references_with_stock,
        out_of_stock=totals.out_of_stock,
        overstock=totals.overstock,
        overstock_value=totals.overstock_value,
        no_sales=totals.no_sales,
        no_sales_value=totals.no_sales_value,
    )


def national(rows: Iterable[CenterTotals]) -> CenterTotals:
    """The sum of every center (a reference counts once per center it is in)."""

    rows = list(rows)
    segments: dict[str, Decimal] = {}
    for row in rows:
        for segment, value in row.stock_by_segment.items():
            segments[segment] = segments.get(segment, ZERO) + value
    return CenterTotals(
        co="",
        stock_by_segment=segments,
        stock=sum((row.stock for row in rows), ZERO),
        cost=sum((row.cost for row in rows), ZERO),
        references_with_stock=sum(row.references_with_stock for row in rows),
        out_of_stock=sum(row.out_of_stock for row in rows),
        overstock=sum(row.overstock for row in rows),
        overstock_value=sum((row.overstock_value for row in rows), ZERO),
        no_sales=sum(row.no_sales for row in rows),
        no_sales_value=sum((row.no_sales_value for row in rows), ZERO),
    )


class InventoryService:
    """Reads the stock and the sales live from the warehouse; it keeps nothing."""

    def __init__(
        self,
        source: InventorySource,
        calendar: Calendar,
        default_window_days: int = 90,
        max_window_days: int = 365,
        default_overstock_days: int = 60,
    ) -> None:
        """Create the service.

        Args:
            source (InventorySource): The warehouse reads.
            calendar (Calendar): Today in Bogotá and Colombia's holidays.
            default_window_days (int): Sales days when the screen does not say.
            max_window_days (int): The longest window allowed.
            default_overstock_days (int): Days of inventory that make overstock by default.
        """

        self.source = source
        self.calendar = calendar
        self.default_window_days = default_window_days
        self.max_window_days = max_window_days
        self.default_overstock_days = default_overstock_days

    def filters(
        self,
        *,
        co: str | None = None,
        category: str | None = None,
        subcategory: str | None = None,
        line: str | None = None,
        manufacturer: str | None = None,
        supplier: str | None = None,
        channel: str | None = None,
        segments: Iterable[str] | None = None,
        window_days: int | None = None,
        overstock_days: int | None = None,
        basis: str | None = None,
    ) -> InventoryFilters:
        """Checked filters, with the defaults filled in.

        Raises:
            InvalidInputError: An unknown segment or basis, or days out of range.
        """

        chosen = tuple(
            dict.fromkeys(item.strip().lower() for item in (segments or ()) if item.strip())
        )
        unknown = [item for item in chosen if item not in SEGMENTS]
        if unknown:
            raise InvalidInputError(f"Segmento de bodega desconocido: {', '.join(unknown)}")
        window = self.default_window_days if window_days is None else window_days
        if not 1 <= window <= self.max_window_days:
            raise InvalidInputError(f"La ventana de venta va de 1 a {self.max_window_days} días")
        overstock = self.default_overstock_days if overstock_days is None else overstock_days
        if overstock < 1:
            raise InvalidInputError("El sobreinventario se mide desde 1 día")
        day_basis = (basis or DAY_BASES[0]).strip().lower()
        if day_basis not in DAY_BASES:
            raise InvalidInputError("Los días son «calendario» o «habiles»")
        defaults = InventoryFilters()
        return InventoryFilters(
            co=_text(co),
            category=_text(category),
            subcategory=_text(subcategory),
            line=_text(line),
            manufacturer=_text(manufacturer),
            supplier=_text(supplier),
            channel=_text(channel),
            segments=tuple(item for item in SEGMENTS if item in chosen) or defaults.segments,
            window_days=window,
            overstock_days=overstock,
            basis=day_basis,
        )

    def window(self, filters: InventoryFilters) -> Window:
        """The whole days before today the sales are read from."""

        today = self.calendar.today()
        # The longest window reaches into the year before.
        start = date(today.year - 1, 1, 1)
        return sales_window(today, filters.window_days, self.calendar.holidays(start, today))

    async def summary(self, filters: InventoryFilters) -> Summary:
        """The table by operation center, ordered by code, and its national total."""

        window = self.window(filters)
        totals, names = await self.source.centers(filters, window)
        totals = sorted(totals, key=lambda item: item.co)
        rows = [center_row(item, names.get(item.co), window) for item in totals]
        total = center_row(national(totals), "Nacional", window)
        return Summary(filters, window, rows, total, await self.source.stock_taken_at())

    async def items(
        self,
        filters: InventoryFilters,
        *,
        status: str | None = None,
        search: str | None = None,
        sort: str = "value",
        order: str = "desc",
        page: int = 1,
        size: int = 50,
    ) -> Items:
        """A page of references (one per operation center they are in).

        Raises:
            InvalidInputError: An unknown status or sort, or a page out of range.
        """

        if status is not None and status not in STATUSES:
            raise InvalidInputError(f"Estado desconocido: {status}")
        if sort not in ITEM_SORTS:
            raise InvalidInputError(f"Orden desconocido: {sort}")
        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página desde 1 y tamaño de 1 a {MAX_PAGE_SIZE}")
        window = self.window(filters)
        found = await self.source.items(
            filters,
            window,
            status=status,
            search=_text(search),
            sort=sort,
            descending=order != "asc",
            offset=(page - 1) * size,
            limit=size,
        )
        return Items(filters, window, found)

    async def options(self) -> Options:
        """The values the filters offer."""

        return await self.source.options()
