"""Nivel de servicio de proveedores: the lines of the fulfilled purchase orders and their rules.

It replaces the area's own application (2026-12-03). The base is every line of the purchase
orders («ODC») SIESA closed as fulfilled: the DWH view ``consumo.ordenes_compra_lineas`` (DWH PR
#174) with the order's fulfilled time and the line in state 3. Rules (``docs/nivel-servicio-
proveedores.md``):

- **Delivery date** («Fecha entrega real»): the purchase entries («EA», ENTRADA POR COMPRAS) of
  the line: same C.O., order, reference and warehouse. A line delivered in parts has a first and
  a last entry. *On time* is the first one (2026-12-04, OTIF: «llega a tiempo parcial»); *in
  full* is nothing pending («llega completo»).
- **Order date that counts** («Fecha orden original»): a supplier that delivers in parts gets a
  new order for the rest, whose «Docto. referencia» names the original order. When that
  reference is an order of the same supplier, older than this one, its date counts
  (*automática*); a reference that looks like an order and is not one of the supplier stays
  *por revisar* until someone types the original order by hand (*manual*, validated the same
  way). Without a reference the order's own date counts.
- **Deadline**: that date plus the supplier's delivery days in the C.O. (the area's «Tiempos de
  entrega» table, by C.O. and NIT), in working days Monday to Saturday by default (calendar days
  with ``SUPPLIER_SERVICE_LEVEL_BUSINESS_DAYS=false``). On the area's base of 2026-12-01, 81 % of
  the lines with an entry and a delivery time were on time by working days, 70 % by calendar
  days; the area's own board showed 78 % (to confirm with the area).
- **Status of a line**: *cumplida* when the first entry arrived by the deadline, *incumplida*
  after it, *sin_entrada* when nothing arrived (the whole line is short) and *sin_tiempo* when
  the supplier has no delivery days in that C.O.
- **Dashboard (OTIF)**: by order. An order is *admitted* when its supplier has delivery days in
  the C.O.; *on time* when its first entry arrived by the deadline; *in full* when no line is
  pending; *complete (OTIF)* when both. OTIF = on time % × in full %.
- **ABCD**: suppliers (NIT) and references (SKU) ranked by the value ordered in the period, the
  largest first: A while the running share is at most 80 %, B up to 95 %, C up to 99 %, D after
  (the cuts of Nivel de servicio).
- **KPIs**: lines on time out of every line; value received out of the value ordered (gross:
  price × quantity ordered; the pending value is price × quantity pending); order dates
  corrected automatically and the ones to review.
- **Reasons**: two catalogs. A late line takes a reason of *incumplimiento* (in tiempo de
  entrega); a line with quantity pending takes one of *faltante*. Each reason says who answers
  for it (PROVEEDOR, JDH, COMPRAS, EXTERNO).
- **Automatic «AGOTADO»** (2026-12-18): a line with something entered (quantity > 0) and
  something pending takes the shortage reason «AGOTADO» on its own, worked out again on every
  run (it goes away when the rule stops holding). A shortage reason given by a person is never
  replaced. Nivel de servicio (sales orders) reads these reasons by product, C.O. and month.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

ZERO = Decimal(0)
ONE = Decimal(1)

# The two catalogs of reasons.
DELAY = "incumplimiento"
SHORTAGE = "faltante"
REASON_KINDS = (DELAY, SHORTAGE)

# The status of a line.
ON_TIME = "cumplida"
LATE = "incumplida"
NO_ENTRY = "sin_entrada"
NO_LEAD_TIME = "sin_tiempo"
STATUSES = (ON_TIME, LATE, NO_ENTRY, NO_LEAD_TIME)

# Where the order date that counts comes from.
DATE_FROM_ORDER = "pedido"
DATE_AUTOMATIC = "automatica"
DATE_MANUAL = "manual"
DATE_TO_REVIEW = "por_revisar"
DATE_SOURCES = (DATE_FROM_ORDER, DATE_AUTOMATIC, DATE_MANUAL, DATE_TO_REVIEW)

# What the job found in a line's «Docto. referencia».
REFERENCE_NONE = "none"
REFERENCE_FOUND = "auto"
REFERENCE_REVIEW = "review"

DELIVERY_TYPES = ("DIRECTA", "INDIRECTA", "TRASLADO")
# The purchase order documents that count; «OCI» (imports, in dollars) stays out until the area
# says otherwise.
DOCUMENT_TYPES = ("ODC",)
DEFAULT_DOCUMENT_TYPE = "ODC"
# Links followed from an order to its original one (an order of an order of …).
MAX_REFERENCE_HOPS = 5

LINE_SORTS = (
    "fulfilled",
    "order_date",
    "effective_date",
    "entry_date",
    "document",
    "co",
    "supplier",
    "sku",
    "reference",
    "qty_pending",
    "value_pending",
    "value",
    "days_late",
)
ORDER_SORTS = (
    "late_lines",
    "late_value",
    "value",
    "order_date",
    "entry_date",
    "document",
    "co",
    "supplier",
)
WITHOUT_REASON = "none"
# The shortage reason the job gives on its own (2026-12-18): a line with something entered and
# something pending is «AGOTADO» unless a person gave another reason.
OUT_OF_STOCK_REASON = "agotado"
OUT_OF_STOCK_ACTOR = "Automático: entrada con pendiente"
MAX_REASON_NAME = 120
MAX_RESPONSIBLE = 60
MAX_NOTE = 500
MAX_LEAD_DAYS = 365

_ORDER_DOCUMENT = re.compile(r"^\s*(?:([A-Za-z]{2,4})\s*-?\s*)?0*(\d{1,10})\s*$")
_DOCUMENT_ALIASES = {"OC": "ODC", "ODC": "ODC", "OCI": "OCI"}


def normalize_co(value: object) -> str | None:
    """``1`` or ``"1"`` → ``"001"``; a code that is not a number is kept trimmed."""

    if value is None:
        return None
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text:
        return None
    return text.zfill(3) if text.isdigit() else text.upper()


def normalize_nit(value: object) -> str | None:
    """The NIT's digits, without the check digit after a dash (``"860002130-1"`` →
    ``"860002130"``)."""

    if value is None:
        return None
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    text = text.split("-")[0]
    digits = "".join(c for c in text if c.isdigit())
    return digits or None


def order_document(value: str | None) -> str | None:
    """An order number as the warehouse writes it: ``"ODC-00035123"``, ``"odc 35123"``,
    ``"OC-35123"`` and ``"35123"`` are ``"ODC-35123"``; ``None`` when it is not an order
    number (``"FE190"``, ``"ASIGNACION"``)."""

    if value is None:
        return None
    match = _ORDER_DOCUMENT.match(str(value))
    if match is None:
        return None
    prefix = (match.group(1) or DEFAULT_DOCUMENT_TYPE).upper()
    kind = _DOCUMENT_ALIASES.get(prefix)
    if kind is None:
        return None
    return f"{kind}-{int(match.group(2))}"


@dataclass(frozen=True)
class OrderHeader:
    """A purchase order as the job copies it: enough to find an original order and check it."""

    co: str
    document: str
    order_date: date
    supplier_nit: str | None
    supplier_label: str | None
    # The order's «Docto. referencia», as typed in SIESA.
    reference: str | None
    status_code: int | None = None


@dataclass(frozen=True)
class EntrySummary:
    """The purchase entries of one order line: when they arrived and how much."""

    co: str
    document: str
    sku: str
    warehouse: str | None
    first_on: date
    last_on: date
    qty: Decimal
    documents: tuple[str, ...]


@dataclass(frozen=True)
class PurchaseLine:
    """A line of a fulfilled purchase order, as the job keeps it.

    ``line_key`` is the warehouse's key of the SIESA line (t421): stable between loads. The
    entries and the original order are filled by the job from the purchase entries and the
    copied order headers.
    """

    line_key: str
    order_key: str | None
    document: str
    co: str
    order_date: date
    # When SIESA closed the order (Bogotá): the period counts by its day.
    fulfilled_at: datetime | None
    fulfilled_on: date
    expected_on: date | None
    updated_at: datetime | None
    warehouse: str | None
    sku: str
    description: str | None
    # The commercial supplier, ``"396 - NESTLE DE COLOMBIA S.A."``.
    supplier_label: str | None
    # The order's supplier.
    supplier_nit: str | None
    supplier_name: str | None
    qty_ordered: Decimal
    qty_received: Decimal
    qty_pending: Decimal
    unit_price: Decimal
    value_ordered: Decimal
    value_pending: Decimal
    reference: str | None
    first_entry_on: date | None = None
    last_entry_on: date | None = None
    entry_documents: str | None = None
    reference_status: str = REFERENCE_NONE
    original_document: str | None = None
    original_co: str | None = None
    original_date: date | None = None

    @property
    def is_pending(self) -> bool:
        return self.qty_pending > 0

    def header(self) -> OrderHeader:
        return OrderHeader(
            co=self.co,
            document=self.document,
            order_date=self.order_date,
            supplier_nit=self.supplier_nit,
            supplier_label=self.supplier_label,
            reference=self.reference,
        )


@dataclass(frozen=True)
class Resolution:
    """What a «Docto. referencia» resolves to: ``REFERENCE_FOUND`` with the original order,
    ``REFERENCE_REVIEW`` (it looks like an order and none of the supplier matches) or
    ``REFERENCE_NONE``."""

    status: str
    original: OrderHeader | None = None


def _candidates(
    order: OrderHeader, document: str, lookup: Callable[[str], Iterable[OrderHeader]]
) -> list[OrderHeader]:
    return [
        header
        for header in lookup(document)
        if header.supplier_nit
        and header.supplier_nit == order.supplier_nit
        and (header.co, header.document) != (order.co, order.document)
        and header.order_date <= order.order_date
    ]


def _pick(order: OrderHeader, candidates: list[OrderHeader]) -> OrderHeader:
    """The same C.O. first; else the most recent order of the supplier with that number."""

    same = [header for header in candidates if header.co == order.co]
    pool = same or candidates
    return max(pool, key=lambda header: (header.order_date, header.co))


def resolve_original(
    order: OrderHeader,
    lookup: Callable[[str], Iterable[OrderHeader]],
    max_hops: int = MAX_REFERENCE_HOPS,
) -> Resolution:
    """The original order an order's «Docto. referencia» points to.

    The reference must be an order number (``"35123"``, ``"ODC-35123"``) of an order of the same
    supplier (NIT), other than this one and not newer. When the original references another
    order in turn, the chain is followed (at most ``max_hops``, never in a circle).

    Args:
        order (OrderHeader): The fulfilled order.
        lookup (Callable[[str], Iterable[OrderHeader]]): The copied orders with a number, in any
            C.O.

    Returns:
        Resolution: The original order, or why there is none.
    """

    document = order_document(order.reference)
    if document is None:
        return Resolution(REFERENCE_NONE)
    candidates = _candidates(order, document, lookup)
    if not candidates:
        return Resolution(REFERENCE_REVIEW)
    current = _pick(order, candidates)
    seen = {(order.co, order.document), (current.co, current.document)}
    for _ in range(max_hops - 1):
        following = order_document(current.reference)
        if following is None:
            break
        further = [
            header
            for header in _candidates(current, following, lookup)
            if (header.co, header.document) not in seen
        ]
        if not further:
            break
        current = _pick(current, further)
        seen.add((current.co, current.document))
    return Resolution(REFERENCE_FOUND, current)


def check_original(order: OrderHeader, original: OrderHeader | None) -> None:
    """Raise unless ``original`` may be the original order of ``order`` (a manual correction).

    Raises:
        ValueError: No such order, another supplier, the same order or a newer one.
    """

    if original is None:
        raise ValueError("La orden de compra no existe")
    if (original.co, original.document) == (order.co, order.document):
        raise ValueError("La orden original no puede ser la misma orden")
    if not original.supplier_nit or original.supplier_nit != order.supplier_nit:
        raise ValueError("La orden de compra es de otro proveedor")
    if original.order_date > order.order_date:
        raise ValueError("La orden original es posterior a la orden")


def deadline(
    effective_date: date, lead_days: int | None, business_days: bool = False
) -> date | None:
    """The last day the supplier could deliver: the order date that counts + its days.

    With ``business_days`` the days are working days, Monday to Saturday (Sundays skipped;
    holidays are not counted yet).
    """

    if lead_days is None:
        return None
    if not business_days:
        return effective_date + timedelta(days=lead_days)
    day = effective_date
    counted = 0
    while counted < lead_days:
        day += timedelta(days=1)
        if day.isoweekday() != 7:
            counted += 1
    return day


def delivery_status(
    first_entry_on: date | None,
    effective_date: date,
    lead_days: int | None,
    business_days: bool = False,
) -> str:
    """``cumplida``, ``incumplida``, ``sin_entrada`` or ``sin_tiempo`` by the first delivery
    (the SQL of the repository says the same)."""

    if first_entry_on is None:
        return NO_ENTRY
    limit = deadline(effective_date, lead_days, business_days)
    if limit is None:
        return NO_LEAD_TIME
    return ON_TIME if first_entry_on <= limit else LATE


@dataclass(frozen=True)
class Reason:
    """Why a line was late («INCUMPLIDO») or short («AGOTADO») and who answers for it."""

    id: UUID
    kind: str
    code: str
    name: str
    responsible: str
    is_active: bool
    sort_order: int


@dataclass(frozen=True)
class LeadTime:
    """The days a supplier (NIT) takes to deliver in a C.O., and how it delivers."""

    co: str
    nit: str
    supplier_name: str | None
    days: int | None
    delivery_type: str | None
    updated_by: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class OrderCorrection:
    """The original order typed by hand for an order (all its lines)."""

    co: str
    document: str
    original_co: str
    original_document: str
    original_date: date
    corrected_by: str
    corrected_at: datetime


@dataclass(frozen=True)
class LineRow:
    """A stored line with what the platform adds: its status, dates and reasons."""

    line: PurchaseLine
    status: str
    effective_date: date
    date_source: str
    original_document: str | None
    deadline: date | None
    lead_days: int | None
    delivery_type: str | None
    days_late: int | None
    delay_reason: Reason | None = None
    delay_by: str | None = None
    delay_at: datetime | None = None
    shortage_reason: Reason | None = None
    shortage_by: str | None = None
    shortage_at: datetime | None = None
    note: str | None = None
    note_by: str | None = None
    note_at: datetime | None = None


@dataclass(frozen=True)
class LineFilters:
    """What narrows the lines; the period is the day the order was fulfilled."""

    since: date
    until: date
    co: str | None = None
    # The order's supplier, by NIT.
    supplier: str | None = None
    # One order, exactly (``ODC-35123``).
    document: str | None = None
    # Reference, description or order.
    q: str | None = None
    status: str | None = None
    delay_reason_id: UUID | None = None
    delay_without_reason: bool = False
    shortage_reason_id: UUID | None = None
    shortage_without_reason: bool = False
    # ``True``: only the lines with quantity pending.
    pending: bool | None = None
    # Only the lines whose order date has to be reviewed.
    dates_to_review: bool = False
    # One reference, exactly (a click on an item row of the dashboard).
    sku: str | None = None
    # The ABCD class of the supplier or of the reference in the period.
    supplier_class: str | None = None
    item_class: str | None = None
    # Who answers for the reason of the late or short lines.
    delay_responsible: str | None = None
    shortage_responsible: str | None = None


@dataclass(frozen=True)
class Totals:
    """The sums behind the KPIs of a set of lines."""

    lines: int = 0
    on_time: int = 0
    late: int = 0
    no_entry: int = 0
    no_lead_time: int = 0
    lines_pending: int = 0
    late_without_reason: int = 0
    pending_without_reason: int = 0
    value: Decimal = ZERO
    value_pending: Decimal = ZERO
    dates_automatic: int = 0
    dates_manual: int = 0
    dates_to_review: int = 0

    @property
    def lines_ratio(self) -> Decimal | None:
        """Lines on time out of every line."""

        return None if self.lines <= 0 else Decimal(self.on_time) / Decimal(self.lines)

    @property
    def value_ratio(self) -> Decimal | None:
        """Value received out of the value ordered."""

        if self.value <= 0:
            return None
        return min(max(ONE - self.value_pending / self.value, ZERO), ONE)


@dataclass(frozen=True)
class OrderFilters:
    """What narrows the late orders (Novedades por incumplimiento de entrega)."""

    since: date
    until: date
    co: str | None = None
    supplier: str | None = None
    # Part of the order number.
    document: str | None = None
    # Only the orders with some late line without reason.
    without_reason: bool = False


@dataclass(frozen=True)
class OrderGroup:
    """A fulfilled order with late lines: C.O. + supplier + order."""

    co: str
    document: str
    supplier_nit: str | None
    supplier_label: str | None
    supplier_name: str | None
    order_date: date
    effective_date: date
    lines: int
    late_lines: int
    late_without_reason: int
    value: Decimal
    late_value: Decimal
    first_entry_on: date | None
    last_entry_on: date | None
    # The reason when every late line has the same one.
    reason: Reason | None
    # The late lines have different reasons (or some none and some one).
    mixed_reasons: bool


# --- Dashboard ---

CLASSES = ("A", "B", "C", "D")
# A supplier or reference with nothing ordered in the period.
DEFAULT_CLASS = "D"
# What the dashboard's tables group by. A pair (``supplier_item``) also gives the second key in
# ``detail_key``. Each one narrows the dashboard with the filters of :data:`DIMENSION_FILTERS`
# (the hierarchy of the tables, like Nivel de servicio).
DIMENSIONS = (
    "co",
    "supplier",
    "item",
    "supplier_item",
    "co_supplier",
    "supplier_class",
    "item_class",
    "supplier_item_class",
    "delay_reason",
    "shortage_reason",
)
# Dimension → (filter of the key, filter of the detail key).
DIMENSION_FILTERS: dict[str, tuple[str, str | None]] = {
    "co": ("co", None),
    "supplier": ("supplier", None),
    "item": ("sku", None),
    "supplier_item": ("supplier", "sku"),
    "co_supplier": ("co", "supplier"),
    "supplier_class": ("supplier_class", None),
    "item_class": ("item_class", None),
    "supplier_item_class": ("supplier", "item_class"),
    "delay_reason": ("delay_reason", None),
    "shortage_reason": ("shortage_reason", None),
}
GROUP_SORTS = (
    "value",
    "value_pending",
    "lines",
    "orders",
    "on_time",
    "in_full",
    "otif",
    "name",
    "key",
)
NO_REASON_LABEL = "SIN MOTIVO"


@dataclass(frozen=True)
class Cuts:
    """The running shares that close classes A, B and C; the rest is D."""

    a: Decimal = Decimal("0.80")
    b: Decimal = Decimal("0.95")
    c: Decimal = Decimal("0.99")

    def __post_init__(self) -> None:
        if not ZERO < self.a < self.b < self.c < ONE:
            raise ValueError("ABCD cuts must satisfy 0 < A < B < C < 1")

    @classmethod
    def parse(cls, text: str) -> Cuts:
        """``"0.80,0.95,0.99"`` → the cuts.

        Raises:
            ValueError: Not three ascending fractions.
        """

        parts = [Decimal(part.strip()) for part in text.split(",") if part.strip()]
        if len(parts) != 3:
            raise ValueError("ABCD cuts need three fractions, e.g. 0.80,0.95,0.99")
        return cls(*parts)

    def of(self, cumulative: Decimal) -> str:
        if cumulative <= self.a:
            return "A"
        if cumulative <= self.b:
            return "B"
        return "C" if cumulative <= self.c else "D"


def _ratio(part: Decimal | int, whole: Decimal | int) -> Decimal | None:
    whole = Decimal(whole)
    if whole <= 0:
        return None
    return min(max(Decimal(part) / whole, ZERO), ONE)


@dataclass(frozen=True)
class OtifTotals:
    """The sums behind the dashboard's cards, by order and by line.

    - Orders: ``orders`` issued (fulfilled in the period), ``admitted`` (the supplier has
      delivery days in the C.O.), ``on_time`` (admitted, first entry by the deadline),
      ``in_full`` (no line pending) and ``otif`` (admitted, on time and in full).
    - Lines: asked, with something pending; quantities and values asked and pending.
    """

    orders: int = 0
    admitted: int = 0
    on_time: int = 0
    in_full: int = 0
    otif: int = 0
    lines: int = 0
    lines_pending: int = 0
    lines_on_time: int = 0
    lines_late: int = 0
    qty: Decimal = ZERO
    qty_pending: Decimal = ZERO
    value: Decimal = ZERO
    value_pending: Decimal = ZERO
    items: int = 0
    suppliers: int = 0

    @property
    def qty_received(self) -> Decimal:
        return self.qty - self.qty_pending

    @property
    def value_received(self) -> Decimal:
        return self.value - self.value_pending

    @property
    def lines_received(self) -> int:
        """Lines with nothing pending."""

        return self.lines - self.lines_pending

    @property
    def late(self) -> int:
        """Admitted orders not on time."""

        return self.admitted - self.on_time

    @property
    def qty_ratio(self) -> Decimal | None:
        return _ratio(self.qty_received, self.qty)

    @property
    def value_ratio(self) -> Decimal | None:
        return _ratio(self.value_received, self.value)

    @property
    def lines_ratio(self) -> Decimal | None:
        return _ratio(self.lines_received, self.lines)

    @property
    def on_time_ratio(self) -> Decimal | None:
        """Orders on time out of the admitted ones (NS of «Tiempo de entrega»)."""

        return _ratio(self.on_time, self.admitted)

    @property
    def in_full_ratio(self) -> Decimal | None:
        """Orders with nothing pending out of the issued ones."""

        return _ratio(self.in_full, self.orders)

    @property
    def otif_ratio(self) -> Decimal | None:
        """On time × in full, as the area's board."""

        if self.on_time_ratio is None or self.in_full_ratio is None:
            return None
        return self.on_time_ratio * self.in_full_ratio


@dataclass(frozen=True)
class DashboardGroup:
    """The lines that share a key (a supplier, a reference, a class, a reason …)."""

    key: str | None
    name: str | None
    totals: OtifTotals
    detail_key: str | None = None
    detail_name: str | None = None
    # The commercial supplier label (``"396 - NESTLE"``), on supplier rows.
    label: str | None = None
    # The ABCD class of the supplier and of the reference, on their rows.
    supplier_class: str | None = None
    item_class: str | None = None
    # Who answers for the reason, on reason rows.
    responsible: str | None = None


@dataclass(frozen=True)
class SyncReport:
    since: date | None
    until: date | None
    orders: int = 0
    read: int = 0
    upserted: int = 0
    removed: int = 0
    voided: int = 0
    with_entries: int = 0
    references_found: int = 0
    references_to_review: int = 0
    skipped: str | None = None
    months: tuple[str, ...] = ()
    months_missing: int = 0
    # Lines that took the automatic shortage reason «AGOTADO» this run, and that lost it.
    out_of_stock_given: int = 0
    out_of_stock_removed: int = 0

    def as_dict(self) -> dict:
        return {
            "since": self.since.isoformat() if self.since else None,
            "until": self.until.isoformat() if self.until else None,
            "orders": self.orders,
            "read": self.read,
            "upserted": self.upserted,
            "removed": self.removed,
            "voided": self.voided,
            "with_entries": self.with_entries,
            "references_found": self.references_found,
            "references_to_review": self.references_to_review,
            "skipped": self.skipped,
            "months": list(self.months),
            "months_missing": self.months_missing,
            "out_of_stock_given": self.out_of_stock_given,
            "out_of_stock_removed": self.out_of_stock_removed,
        }


# --- Periods ---


def month_start(day: date) -> date:
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    """The first day of the month ``months`` away from ``day``'s month."""

    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def month_chunks(since: date, until: date) -> list[tuple[date, date]]:
    """The days split by calendar month, in order."""

    chunks: list[tuple[date, date]] = []
    start = since
    while start <= until:
        end = min(add_months(start, 1) - timedelta(days=1), until)
        chunks.append((start, end))
        start = end + timedelta(days=1)
    return chunks


def months_to_copy(start: date, window_since: date, loaded: set[date], limit: int) -> list[date]:
    """The whole months before the window the job still has to copy, the most recent first."""

    months: list[date] = []
    month = month_start(start)
    while month < window_since:
        if month not in loaded:
            months.append(month)
        month = add_months(month, 1)
    return sorted(months, reverse=True)[: max(limit, 0)]


__all__ = [
    "CLASSES",
    "DIMENSIONS",
    "DIMENSION_FILTERS",
    "GROUP_SORTS",
    "NO_REASON_LABEL",
    "Cuts",
    "DashboardGroup",
    "OtifTotals",
    "DATE_AUTOMATIC",
    "DATE_FROM_ORDER",
    "DATE_MANUAL",
    "DATE_SOURCES",
    "DATE_TO_REVIEW",
    "DELAY",
    "DELIVERY_TYPES",
    "DOCUMENT_TYPES",
    "LATE",
    "LINE_SORTS",
    "NO_ENTRY",
    "NO_LEAD_TIME",
    "ON_TIME",
    "ORDER_SORTS",
    "OUT_OF_STOCK_ACTOR",
    "OUT_OF_STOCK_REASON",
    "REASON_KINDS",
    "REFERENCE_FOUND",
    "REFERENCE_NONE",
    "REFERENCE_REVIEW",
    "SHORTAGE",
    "STATUSES",
    "WITHOUT_REASON",
    "EntrySummary",
    "LeadTime",
    "LineFilters",
    "LineRow",
    "OrderCorrection",
    "OrderFilters",
    "OrderGroup",
    "OrderHeader",
    "PurchaseLine",
    "Reason",
    "Resolution",
    "SyncReport",
    "Totals",
    "add_months",
    "check_original",
    "deadline",
    "delivery_status",
    "month_chunks",
    "month_start",
    "months_to_copy",
    "normalize_co",
    "normalize_nit",
    "order_document",
    "resolve_original",
]
