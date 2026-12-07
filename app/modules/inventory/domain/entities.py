"""Inventarios: today's stock of each operation center against the cost of its sales.

Rules agreed with the area (2026-12-07):

- **Warehouse segments.** Each warehouse falls in one: ``bp`` (SIESA group «BP», the main
  warehouses), ``bsp`` (group «BSP», on-demand requests), ``promocional`` (the PROMOCIONES group)
  or ``otras`` (every other one: in transit, supplier returns, satellites...). The screen shows
  all four; the figures count the warehouses chosen: whole segments plus single warehouses
  (2026-12-07: «una o varias bodegas» of any group). With neither, all but the promotional ones.
  The sales are the ones the chosen warehouses dispatched, so both sides measure the same
  warehouses.
- **Operation center** of the stock and of the sales: the warehouse's.
- **Breakdowns.** The table groups by operation center (default), warehouse, category,
  subcategory, line, manufacturer or supplier. By warehouse each row is one chosen warehouse
  with the sales it dispatched, and a reference is out of stock in that warehouse; in the other
  breakdowns a reference is measured in its operation center.
- **Cost** of the stock: the average cost per installation (``costo_prom_tot_ins``), the one
  SIESA's reports show and the only one with month-end history.
- **Cost of sales:** ``consumo.ventas.costo`` of the window (returns subtract), without the
  commercial-discount article. The channel filter is the customer's current channel, and it only
  narrows the sales: the stock has no channel.
- **Days of inventory** = stock ÷ (cost of sales ÷ days of the window), in calendar days by
  default (as the area's board) or in working days (Monday to Saturday without Colombia's public
  holidays).
- **Out of stock with sales:** a reference sold in the window whose stock in the segments is zero
  or less (also when it has no stock row at all).
- **Overstock:** a reference with stock and sales whose days of inventory reach the threshold.
  A reference with stock that sold no units in the window is counted apart, **without sales**.
"""

from __future__ import annotations

from collections.abc import Container, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

ZERO = Decimal(0)

SEGMENT_BP = "bp"
SEGMENT_BSP = "bsp"
SEGMENT_PROMOTIONAL = "promocional"
SEGMENT_OTHER = "otras"
SEGMENTS = (SEGMENT_BP, SEGMENT_BSP, SEGMENT_PROMOTIONAL, SEGMENT_OTHER)
SEGMENT_LABELS = {
    SEGMENT_BP: "Bodegas principales (BP)",
    SEGMENT_BSP: "Solicitudes puntuales (BSP)",
    SEGMENT_PROMOTIONAL: "Promocionales",
    SEGMENT_OTHER: "Otras bodegas",
}
DEFAULT_SEGMENTS = (SEGMENT_BP, SEGMENT_BSP, SEGMENT_OTHER)

BASIS_CALENDAR = "calendario"
BASIS_WORKING = "habiles"
DAY_BASES = (BASIS_CALENDAR, BASIS_WORKING)

STATUS_OUT_OF_STOCK = "agotada"
STATUS_OVERSTOCK = "sobreinventario"
STATUS_NO_SALES = "sin_venta"
STATUS_NORMAL = "normal"
STATUSES = (STATUS_OUT_OF_STOCK, STATUS_OVERSTOCK, STATUS_NO_SALES, STATUS_NORMAL)

ITEM_SORTS = ("value", "cost", "days", "sku", "description", "co", "qty", "warehouse")

BY_CO = "co"
BY_WAREHOUSE = "bodega"
BY_CATEGORY = "categoria"
BY_SUBCATEGORY = "subcategoria"
BY_LINE = "linea"
BY_MANUFACTURER = "fabricante"
BY_SUPPLIER = "proveedor"
DIMENSIONS = (
    BY_CO,
    BY_WAREHOUSE,
    BY_CATEGORY,
    BY_SUBCATEGORY,
    BY_LINE,
    BY_MANUFACTURER,
    BY_SUPPLIER,
)
# Rows without a value in the products master (a reference without category, say).
WITHOUT_VALUE = {
    BY_CATEGORY: "Sin categoría",
    BY_SUBCATEGORY: "Sin subcategoría",
    BY_LINE: "Sin línea",
    BY_MANUFACTURER: "Sin fabricante",
    BY_SUPPLIER: "Sin proveedor",
}


@dataclass(frozen=True)
class Window:
    """The sales days the cost of sales is read from, both ends included."""

    since: date
    until: date
    calendar_days: int
    working_days: int

    def days(self, basis: str) -> int:
        """The days of the window in the basis (``calendario`` or ``habiles``)."""

        return self.working_days if basis == BASIS_WORKING else self.calendar_days


def working_days(since: date, until: date, holidays: Container[date]) -> int:
    """Monday to Saturday, without public holidays, between two days (both included)."""

    count = 0
    day = since
    while day <= until:
        if day.weekday() < 6 and day not in holidays:
            count += 1
        day += timedelta(days=1)
    return count


def sales_window(today: date, days: int, holidays: Container[date]) -> Window:
    """The ``days`` whole days before today: today's sales are still coming in."""

    until = today - timedelta(days=1)
    since = until - timedelta(days=days - 1)
    return Window(since, until, days, working_days(since, until, holidays))


def days_of_inventory(stock: Decimal, cost: Decimal, days: int) -> Decimal | None:
    """Days the stock lasts at the window's pace; ``None`` without sales to measure it."""

    if cost <= ZERO or days <= 0:
        return None
    return max(stock, ZERO) * days / cost


def item_status(
    stock: Decimal, qty: Decimal, cost: Decimal, qty_sold: Decimal, days: int, threshold: int
) -> str:
    """Out of stock with sales, without sales, overstock or normal, in that order.

    Out of stock needs a positive cost of sales, so the service articles (sold, never stocked,
    at cost 0) stay out; without sales goes by the units, so a line SIESA costed at 0 still
    counts as sold.
    """

    if cost > ZERO and qty <= ZERO:
        return STATUS_OUT_OF_STOCK
    if stock > ZERO and qty_sold <= ZERO:
        return STATUS_NO_SALES
    lasting = days_of_inventory(stock, cost, days)
    if lasting is not None and stock > ZERO and qty > ZERO and lasting >= threshold:
        return STATUS_OVERSTOCK
    return STATUS_NORMAL


@dataclass(frozen=True)
class InventoryFilters:
    """What the screens narrow by. Product filters are exact values of ``consumo.productos``."""

    co: str | None = None
    category: str | None = None
    subcategory: str | None = None
    line: str | None = None
    manufacturer: str | None = None
    supplier: str | None = None
    channel: str | None = None
    # The warehouses counted: every warehouse of these segments plus these single warehouses.
    segments: tuple[str, ...] = DEFAULT_SEGMENTS
    warehouses: tuple[str, ...] = ()
    window_days: int = 90
    overstock_days: int = 60
    basis: str = BASIS_CALENDAR


@dataclass(frozen=True)
class GroupRow:
    """One row of a breakdown (or the national total, ``key`` ``None``).

    ``co`` is the operation center of a center's or a warehouse's row; ``segment`` the
    warehouse's segment.
    """

    key: str | None
    name: str | None
    co: str | None
    segment: str | None
    stock_by_segment: Mapping[str, Decimal]
    stock: Decimal
    cost: Decimal
    days: Decimal | None
    working_days: Decimal | None
    references_with_stock: int
    out_of_stock: int
    overstock: int
    overstock_value: Decimal
    no_sales: int
    no_sales_value: Decimal


@dataclass(frozen=True)
class GroupTotals:
    """The sums a breakdown's row is built from, as the warehouse returns them."""

    key: str | None
    name: str | None = None
    co: str | None = None
    segment: str | None = None
    stock_by_segment: Mapping[str, Decimal] = field(default_factory=dict)
    stock: Decimal = ZERO
    cost: Decimal = ZERO
    references_with_stock: int = 0
    out_of_stock: int = 0
    overstock: int = 0
    overstock_value: Decimal = ZERO
    no_sales: int = 0
    no_sales_value: Decimal = ZERO


@dataclass(frozen=True)
class ItemRow:
    """One reference in one operation center, or in one warehouse (``warehouse``)."""

    co: str
    warehouse: str | None
    sku: str | None
    description: str | None
    supplier_code: str | None
    supplier: str | None
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None
    stock: Decimal
    qty: Decimal
    stock_by_segment: Mapping[str, Decimal]
    cost: Decimal
    qty_sold: Decimal
    days: Decimal | None
    status: str
    last_sale: date | None = None


@dataclass(frozen=True)
class ItemPage:
    """A page of references."""

    items: list[ItemRow]
    total: int


@dataclass(frozen=True)
class ProductGroup:
    """A category, subcategory and line of the products master."""

    category: str
    subcategory: str | None
    line: str | None


@dataclass(frozen=True)
class Warehouse:
    """A warehouse with its segment; ``has_stock`` when it holds stock today."""

    code: str
    name: str
    co: str | None
    segment: str
    has_stock: bool
    active: bool = True


@dataclass(frozen=True)
class Options:
    """The values the filters offer."""

    centers: list[tuple[str, str]]
    groups: list[ProductGroup]
    manufacturers: list[str]
    channels: list[str]
    warehouses: list[Warehouse] = field(default_factory=list)
