"""Inventarios: the stock against its sales by operation center, warehouse or product group,
and its references."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.core.errors import InvalidInputError
from app.modules.inventory.domain.entities import (
    BY_CO,
    BY_WAREHOUSE,
    DAY_BASES,
    DIMENSIONS,
    ITEM_SORTS,
    SEGMENTS,
    STATUSES,
    WITHOUT_VALUE,
    ZERO,
    GroupRow,
    GroupTotals,
    InventoryFilters,
    ItemPage,
    Options,
    Window,
    days_of_inventory,
    sales_window,
)
from app.modules.inventory.domain.ports import Calendar, InventorySource

MAX_PAGE_SIZE = 200
MAX_WAREHOUSES = 100


@dataclass(frozen=True)
class Summary:
    """A breakdown with its national total."""

    filters: InventoryFilters
    window: Window
    by: str
    rows: list[GroupRow]
    total: GroupRow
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


def group_row(totals: GroupTotals, window: Window, by: str | None = None) -> GroupRow:
    """A breakdown's row: its sums with the days of inventory in both bases."""

    name = totals.name
    if name is None and totals.key is None and by in WITHOUT_VALUE:
        name = WITHOUT_VALUE[by]
    elif name is None:
        name = totals.key
    return GroupRow(
        key=totals.key,
        name=name,
        co=totals.co,
        segment=totals.segment,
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


def national(rows: Iterable[GroupTotals]) -> GroupTotals:
    """The sum of every row: each breakdown splits the same references without repeats."""

    rows = list(rows)
    segments: dict[str, Decimal] = {}
    for row in rows:
        for segment, value in row.stock_by_segment.items():
            segments[segment] = segments.get(segment, ZERO) + value
    return GroupTotals(
        key=None,
        name="Nacional",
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


def _order(rows: list[GroupTotals], by: str) -> list[GroupTotals]:
    if by in (BY_CO, BY_WAREHOUSE):
        return sorted(rows, key=lambda row: (row.co or "", row.key or ""))
    # Product groups: the largest stock first, the rows without a value last.
    return sorted(rows, key=lambda row: (row.key is None, -row.stock, row.key or ""))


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
        warehouses: Iterable[str] | None = None,
        window_days: int | None = None,
        overstock_days: int | None = None,
        basis: str | None = None,
    ) -> InventoryFilters:
        """Checked filters, with the defaults filled in.

        The warehouses counted are the whole ``segments`` plus the single ``warehouses``; with
        neither, every segment but the promotional one.

        Raises:
            InvalidInputError: An unknown segment or basis, too many warehouses or days out of
                range.
        """

        chosen = tuple(
            dict.fromkeys(item.strip().lower() for item in (segments or ()) if item.strip())
        )
        unknown = [item for item in chosen if item not in SEGMENTS]
        if unknown:
            raise InvalidInputError(f"Segmento de bodega desconocido: {', '.join(unknown)}")
        singles = tuple(
            sorted(
                # As SIESA writes them: two codes carry a lowercase letter (VUPx, BTAx).
                dict.fromkeys(item.strip() for item in (warehouses or ()) if item.strip())
            )
        )
        if len(singles) > MAX_WAREHOUSES:
            raise InvalidInputError(f"Se eligen a lo sumo {MAX_WAREHOUSES} bodegas")
        window = self.default_window_days if window_days is None else window_days
        if not 1 <= window <= self.max_window_days:
            raise InvalidInputError(f"La ventana de venta va de 1 a {self.max_window_days} días")
        overstock = self.default_overstock_days if overstock_days is None else overstock_days
        if overstock < 1:
            raise InvalidInputError("El sobreinventario se mide desde 1 día")
        day_basis = (basis or DAY_BASES[0]).strip().lower()
        if day_basis not in DAY_BASES:
            raise InvalidInputError("Los días son «calendario» o «habiles»")
        picked = tuple(item for item in SEGMENTS if item in chosen)
        if not picked and not singles:
            picked = InventoryFilters().segments
        return InventoryFilters(
            co=_text(co),
            category=_text(category),
            subcategory=_text(subcategory),
            line=_text(line),
            manufacturer=_text(manufacturer),
            supplier=_text(supplier),
            channel=_text(channel),
            segments=picked,
            warehouses=singles,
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

    async def summary(self, filters: InventoryFilters, by: str = BY_CO) -> Summary:
        """A breakdown (by operation center by default) and its national total.

        Raises:
            InvalidInputError: An unknown breakdown.
        """

        if by not in DIMENSIONS:
            raise InvalidInputError(f"Desglose desconocido: {by}")
        window = self.window(filters)
        totals = _order(await self.source.groups(filters, window, by), by)
        rows = [group_row(item, window, by) for item in totals]
        total = group_row(national(totals), window)
        return Summary(filters, window, by, rows, total, await self.source.stock_taken_at())

    async def items(
        self,
        filters: InventoryFilters,
        *,
        by_warehouse: bool = False,
        status: str | None = None,
        search: str | None = None,
        sort: str = "value",
        order: str = "desc",
        page: int = 1,
        size: int = 50,
    ) -> Items:
        """A page of references, one per operation center they are in (or per warehouse).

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
            by_warehouse=by_warehouse,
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
