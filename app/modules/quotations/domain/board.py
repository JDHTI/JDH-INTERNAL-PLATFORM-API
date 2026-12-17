"""The board of Listas principales: every main list in one table.

Each main list keeps its own update underneath (the quoter's engine, its items' review, its
staging and files). The board is the latest update of every main list read as one table:
one row per SKU and list, filtered, sorted and paged on the server (about 50 thousand rows
for the 14 lists on 2026-11-12).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from app.modules.quotations.domain.entities import PriceListLoad, QuotationLine

# The activation date of a load is a Bogotá date.
BOGOTA = ZoneInfo("America/Bogota")

# The filters of the review and of where the list price leaves the margin (the UI's chips).
REVIEW_CHIPS = ("sin_marcar", "por_validar", "validada", "cargada")
MARGIN_CHIPS = ("alza", "objetivo", "encima", "alerta")
# A new price that moves the current one less than the threshold (:data:`MIN_INCREASE`) either
# way, not loaded yet (BI, 2026-12-14: SKU 10360 of list 002 was validated at +0,38 %). The
# board only points it out: it can still be validated and loaded.
UNDER_THRESHOLD = "bajo_umbral"
# A loaded row whose price SIESA does not have (BI, 2026-12-17: SKU 10734 of list 001 was
# marked loaded at $64,874 on 2026-12-15 and SIESA kept $55,143): the list was synced on or
# after the load's activation date, and after the load was marked, and its current price is
# not the loaded one. Putting a price on it again, even the same one, takes it back to the
# staging (:func:`not_applied`).
NOT_APPLIED = "no_aplicada"
CHIPS = REVIEW_CHIPS + MARGIN_CHIPS + (UNDER_THRESHOLD, NOT_APPLIED)
# What goes up and what down (BI, 2026-11-26): the current price under the minimum price goes
# up. A row without a current price is in none: it is «sin precio»; one without a cost or a
# minimum margin, in none either. «transicion» (2026-12-04) is a price that would go down but
# waits for an old dearer lot: the suggestion keeps the current price
# (``QuotationLine.cost_transition``). Daniel, 2026-12-09: «baja» is only a current price whose
# margin with support is more than half a point over the target (the «encima» chip) and not in
# transition; the rest at or over the minimum is «estable». Until then every price at or over
# the minimum was «baja», even one on target.
TRENDS = ("sube", "baja", "estable", "transicion")
NO_LIST_PRICE = "sin_precio"
# A SKU the list should carry and does not (BI, 2026-12-02): active, in stock in one of the
# list's warehouses and without a price on the list. It is an added line until SIESA has it.
NOT_LISTED = "por_asignar"
# Half a point of room either way around the target (decided 2026-11-12).
TARGET_TOLERANCE = Decimal("0.005")
# Least change of the current price that makes a row «sube» or «baja» (2026-11-23; read since
# 2026-12-11, when BI found rows to raise by 0,3 %): the minimum price less than this over the
# current one, or the optimal one less than this under it, is «estable». BI sets it in the
# Ajuste de criterios (``umbral_variacion_listas``); this is its default.
MIN_INCREASE = Decimal("0.01")
SORTS = (
    "lista",
    "sku",
    "precio_actual",
    "margen_actual",
    "precio_nuevo",
    "variacion",
    "existencia",
)
MAX_PAGE_SIZE = 200
# Most rows one bulk action takes ("select every row of the filter").
MAX_KEYS = 10_000


@dataclass(frozen=True)
class BoardFilter:
    """What the board shows: lists (none is every one), text, suppliers, categories, one
    chip, the trend of the new price, only the rows without a list price, only the rows in
    stock (the default; off, the rows the sync read at 0 show too, 2026-11-25), and the
    order."""

    lists: tuple[str, ...] = ()
    q: str | None = None
    suppliers: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    chip: str | None = None
    trend: str | None = None
    without_list_price: bool = False
    # Only the rows pending to be assigned to their list (:data:`NOT_LISTED`).
    not_listed: bool = False
    in_stock: bool = True
    sort: str = "lista"
    descending: bool = False
    # Warehouses (2026-11-26): only the lists that have one of them; with ``in_stock``, only
    # the rows with stock in one of them. The stock shown and sorted is theirs.
    warehouses: tuple[str, ...] = ()
    # The least change that makes a row «sube» or «baja» (:data:`MIN_INCREASE`); the service
    # puts the Ajuste de criterios' value.
    variation: Decimal = MIN_INCREASE
    # «Todos menos» (2026-12-11): the suppliers and categories left out. A row without a
    # supplier or a category stays.
    exclude_suppliers: tuple[str, ...] = ()
    exclude_categories: tuple[str, ...] = ()


@dataclass(frozen=True)
class FacetValue:
    """An option of a filter with the rows it would show."""

    value: str
    count: int


@dataclass(frozen=True)
class BoardFacets:
    """The suppliers and categories of the rows of a filter (2026-12-11, chained filters):
    each one counted under every filter but its own field."""

    suppliers: tuple[FacetValue, ...]
    categories: tuple[FacetValue, ...]


@dataclass(frozen=True)
class WarehouseStock:
    """A row's stock in one of its list's warehouses, as the sync read it."""

    warehouse: str
    warehouse_name: str | None
    on_hand: Decimal
    available: Decimal | None


@dataclass(frozen=True)
class IncreaseInfo:
    """A SKU's latest supplier price increase (``Acumulado Alza Precios`` or a request
    approved in Costos), for the board's tooltip (BI, 2026-12-02): when, how much and why."""

    sku: str
    # When it takes effect, and when the supplier notified it.
    increased_on: date | None
    notified_on: date | None
    old_cost: Decimal | None
    new_cost: Decimal | None
    variation_pct: Decimal | None
    # ``subio``, ``bajo`` or ``estable``, as the workbook says.
    status: str | None
    # The reason: the workbook's «Observaciones».
    reason: str | None
    # SIESA does not have the new cost yet (no system update date).
    pending: bool
    # ``libro`` (the area's workbook) or ``solicitud`` (a supplier's request in Costos).
    source: str


@dataclass(frozen=True)
class BoardRow:
    """One SKU on one main list, with the update it lives in."""

    quotation_id: UUID
    quotation_version: int
    price_list_id: str
    price_list_name: str | None
    line: QuotationLine
    # Stock in the list's warehouses as the sync read it: 0 without stock, ``None`` when it
    # was not read.
    stock_on_hand: Decimal | None = None
    stock_available: Decimal | None = None
    # The stock by warehouse (only the warehouses with some), as the sync read it.
    stock_by_warehouse: tuple[WarehouseStock, ...] = ()
    # The SKU's latest supplier price increase, read with the page (2026-12-02).
    increase: IncreaseInfo | None = None
    # Loaded, and SIESA does not have the loaded price (:data:`NOT_APPLIED`).
    not_applied: bool = False


@dataclass(frozen=True)
class BoardKey:
    """A row of the board: the update and the SKU."""

    quotation_id: UUID
    sku: str


@dataclass(frozen=True)
class BoardList:
    """A main list on the board: its current update (if it was built) and its counts."""

    code: str
    name: str | None
    quotation_id: UUID | None = None
    built_at: datetime | None = None
    line_count: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    # The warehouses whose stock the board reads for the list.
    warehouses: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoardPage:
    rows: tuple[BoardRow, ...]
    total: int
    page: int
    size: int
    # Rows of each chip under every filter but the chip; of each trend (``sube``, ``baja``),
    # ``sin_precio`` and ``por_asignar``, one group of options, under every filter but that
    # group; and ``todos``: every row under the filters but the chip.
    counts: dict[str, int]


def not_applied(line: QuotationLine, load: PriceListLoad | None, built_at: datetime) -> bool:
    """A loaded row whose price SIESA does not have (:data:`NOT_APPLIED`).

    The list's current price is what SIESA had when it was synced (``built_at``). It only
    says something once that sync ran on or after the load's activation date (Bogotá) and
    after the load was marked: before, SIESA may not have the new price yet.
    """

    if load is None or line.load_id != load.id or line.new_price is None:
        return False
    if line.last_price == line.new_price:
        return False
    return load.created_at < built_at and load.activation_date <= built_at.astimezone(BOGOTA).date()


__all__ = [
    "BOGOTA",
    "CHIPS",
    "MARGIN_CHIPS",
    "MAX_KEYS",
    "MAX_PAGE_SIZE",
    "MIN_INCREASE",
    "NOT_APPLIED",
    "NOT_LISTED",
    "NO_LIST_PRICE",
    "REVIEW_CHIPS",
    "TRENDS",
    "SORTS",
    "TARGET_TOLERANCE",
    "UNDER_THRESHOLD",
    "BoardFacets",
    "BoardFilter",
    "BoardKey",
    "BoardList",
    "BoardPage",
    "BoardRow",
    "FacetValue",
    "IncreaseInfo",
    "WarehouseStock",
    "not_applied",
]
