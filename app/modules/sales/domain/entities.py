"""Ventas y márgenes: the rules (2026-12-07).

- **Copy.** A daily job copies ``consumo.ventas`` summed by day, dispatching warehouse,
  reference, the customer's channel and whether the line is the commercial-discount article
  (``NC530535``) into ``sales_daily``: some 100 000 rows a month, read in 7-12 s. Each run copies
  the month in course and the one before (late invoices and returns), and a few missing months
  back to the start. The view reads the copy, never the DWH.
- **Sale** = ``subtotal`` (net of discounts, before VAT; returns subtract). **Cost of sales** =
  ``costo``. **Gross margin** = sale − cost, and its percentage over the sale.
- **Commercial discounts.** The ``NC530535`` lines are kept apart: by default they are left out
  (the company's net sale); ``discounts=incluir`` adds them, as the area's board did (April
  2026: $29 274.6 M without, $29 080.2 M with; the cost, $24 217.0 M, is the same).
- **Operation center** of a sale: the dispatching warehouse's (as Inventarios); a line without
  warehouse keeps the document's.
- **Warehouses:** by default all; the same segments (BP, BSP, promotional, others) and single
  warehouses as Inventarios narrow them.
- **Channel:** the customer's channel when the month was copied (a month copied again takes the
  channel of that day).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

ZERO = Decimal(0)
DISCOUNT_SKU = "NC530535"

GRAIN_DAY = "dia"
GRAIN_MONTH = "mes"
GRAIN_YEAR = "anio"
GRAINS = (GRAIN_DAY, GRAIN_MONTH, GRAIN_YEAR)

BY_CO = "co"
BY_WAREHOUSE = "bodega"
BY_CATEGORY = "categoria"
BY_SUBCATEGORY = "subcategoria"
BY_LINE = "linea"
BY_MANUFACTURER = "fabricante"
BY_SUPPLIER = "proveedor"
BY_CHANNEL = "canal"
BY_REFERENCE = "referencia"
DIMENSIONS = (
    BY_CO,
    BY_WAREHOUSE,
    BY_CATEGORY,
    BY_SUBCATEGORY,
    BY_LINE,
    BY_MANUFACTURER,
    BY_SUPPLIER,
    BY_CHANNEL,
    BY_REFERENCE,
)
GROUP_SORTS = ("sales", "cost", "margin", "margin_pct", "qty", "key")


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month(first: date) -> date:
    return date(first.year + first.month // 12, first.month % 12 + 1, 1)


def month_end(first: date) -> date:
    return next_month(first) - timedelta(days=1)


def months_to_load(today: date, loaded: set[date], start: date, per_run: int) -> list[date]:
    """The months a run copies: this one, the one before, and the oldest missing ones.

    The month in course and the one before are always read again (late invoices and returns);
    then up to ``per_run`` months not copied yet, from the start onwards.
    """

    current = month_start(today)
    previous = month_start(current - timedelta(days=1))
    chosen = [month for month in (previous, current) if month >= month_start(start)]
    missing = []
    month = month_start(start)
    while month < previous:
        if month not in loaded:
            missing.append(month)
        month = next_month(month)
    return missing[:per_run] + chosen


@dataclass(frozen=True)
class DailySale:
    """The copy's grain: a day, warehouse, reference, channel and discount flag."""

    day: date
    co: str
    warehouse: str
    product_key: str
    channel: str
    discount: bool
    sales: Decimal
    cost: Decimal
    qty: Decimal
    lines: int


@dataclass(frozen=True)
class SalesWarehouse:
    """A warehouse with its operation center and segment, as the copy saw it."""

    code: str
    name: str
    co: str | None
    segment: str


@dataclass(frozen=True)
class MonthLoad:
    """A copied month."""

    month: date
    rows: int
    sales: Decimal
    cost: Decimal
    loaded_at: datetime


@dataclass(frozen=True)
class SalesFilters:
    """What the view narrows by; product values are exact."""

    since: date
    until: date
    co: str | None = None
    segments: tuple[str, ...] = ()
    warehouses: tuple[str, ...] = ()
    category: str | None = None
    subcategory: str | None = None
    line: str | None = None
    manufacturer: str | None = None
    supplier: str | None = None
    channel: str | None = None
    reference: str | None = None
    include_discounts: bool = False


@dataclass(frozen=True)
class Totals:
    """Sale, cost and gross margin."""

    sales: Decimal = ZERO
    cost: Decimal = ZERO
    qty: Decimal = ZERO
    lines: int = 0

    @property
    def margin(self) -> Decimal:
        return self.sales - self.cost

    @property
    def margin_pct(self) -> Decimal | None:
        """Gross margin over the sale; ``None`` without sales."""

        return self.margin / self.sales if self.sales else None


@dataclass(frozen=True)
class PeriodRow:
    """A day (``2026-04-03``), month (``2026-04``) or year (``2026``)."""

    period: str
    totals: Totals


@dataclass(frozen=True)
class GroupRow:
    """A row of a breakdown; ``share`` is its part of the sale. ``co`` and ``segment`` are a
    warehouse's; ``name`` is a reference's description or a supplier's name."""

    key: str | None
    name: str | None
    totals: Totals
    share: Decimal | None = None
    co: str | None = None
    segment: str | None = None
