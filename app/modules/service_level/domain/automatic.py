"""The reasons Nivel de servicio gives on its own and the MTS / MTO type of a product (2026-12-18).

**MTS / MTO** (product in each C.O.):

- A product whose short description («descripción corta», ``consumo.productos``) ends in
  «TALLER» is MTO. In SIESA the word comes glued to the code (``…31712324TALLER``, 536
  products on 2026-12-18), so the rule is the end of the text, not a last word.
- Otherwise its sales frequency: the months with net sales (units > 0) in the four closed
  months, over four. More than 50 % (3 or 4 months) is MTS; 50 % or less (0 to 2) is MTO. A
  product with no sales in the C.O. is MTO.
- The four closed months are the previous month and the three before (the user, 2026-12-18:
  a month just begun would turn products MTO for a few days). They are recomputed when the
  month changes.

**Automatic reasons** of a pending line, the first rule that holds (the user, 2026-12-18):

1. «PROMOCIONAL»: sold at a unit value of at most $1 (2026-12-07).
2. What Nivel de servicio de proveedores says of the same product, C.O. and month (the month
   the purchase order and the sales order were fulfilled): «AGOTADO» → «AGOTADO PROVEEDOR»;
   «INCUMPLIDO» → «INCUMPLIMIENTO TIEMPO DE ENTREGA (PROV)»; «BLOQUEO POR CARTERA» → «PAGO
   PROVEEDOR»; «DESCODIFICADO» → «DESCODIFICADO»; «BAJO PEDIDO» → «PENDIENTE POR ENCARGO
   (MTO)». Several of them: the first of that list.
3. «PENDIENTE POR ENCARGO (MTO)»: the product is MTO in the line's C.O.

A reason given by a person (by hand or with the area's workbook) is never replaced. The
automatic ones are worked out again on every run: a line whose rule stopped holding loses its
reason or takes the one that holds now. A reason missing from the catalog or switched off does
not apply, and the next rule is tried.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from app.modules.service_level.domain.entities import PROMOTIONAL_ACTOR, PROMOTIONAL_REASON

MTS = "MTS"
MTO = "MTO"
SUPPLY_TYPES = (MTS, MTO)
# The short descriptions of the products made to order end in this.
MADE_TO_ORDER_SUFFIX = "TALLER"
# The closed months the sales frequency reads, and the share above which a product is MTS.
SUPPLY_MONTHS = 4
MTS_ABOVE = 0.5

# Codes of the reasons of the catalog (``reason_code`` of their names; a reason renamed gets
# another code and its rule stops applying).
SUPPLIER_OUT_OF_STOCK = "agotado-proveedor"
MADE_TO_ORDER_REASON = "pendiente-por-encargo-mto"
# Reason of Nivel de servicio de proveedores (its code) → reason here (its code), by priority.
SUPPLIER_EQUIVALENCES: tuple[tuple[str, str], ...] = (
    ("agotado", SUPPLIER_OUT_OF_STOCK),
    ("incumplido", "incumplimiento-tiempo-de-entrega-prov"),
    ("bloqueo-por-cartera", "pago-proveedor"),
    ("descodificado", "descodificado"),
    ("bajo-pedido", MADE_TO_ORDER_REASON),
)
# Who the automatic reasons show as given by (the promotional one: ``PROMOTIONAL_ACTOR``).
SUPPLIER_ACTOR = "Automático: NS proveedores"
MADE_TO_ORDER_ACTOR = "Automático: producto MTO"


@dataclass(frozen=True)
class SalesFrequency:
    """The months with sales of a product in a C.O. in the window, and its short description."""

    co: str
    sku: str
    months_with_sales: int
    short_description: str | None


@dataclass(frozen=True)
class SupplyType:
    """MTS or MTO of a product in a C.O., and why."""

    co: str
    sku: str
    supply_type: str
    months_with_sales: int
    # MTO because the short description ends in «TALLER».
    by_description: bool


@dataclass(frozen=True)
class SupplyRun:
    """One calculation of the MTS / MTO types: the closed months it read and how many of each
    (the products with sales; one without sales in a C.O. is MTO there)."""

    id: UUID
    period_from: date
    period_to: date
    computed_at: datetime
    # ``None``: the daily job.
    computed_by: str | None
    counts: Mapping[str, int]


@dataclass(frozen=True)
class AutomaticCandidate:
    """A pending line a person gave no reason: what the rules need of it."""

    line_key: str
    co: str | None
    sku: str
    # The month the order was fulfilled (its first day).
    month: date
    # Sold at a unit value of at most the promotional limit.
    low_value: bool
    # The automatic reason it carries now (its code), if any.
    current: str | None


def made_to_order_by_description(short_description: str | None) -> bool:
    """Whether the short description ends in «TALLER» (glued to the code or not)."""

    return (short_description or "").strip().upper().endswith(MADE_TO_ORDER_SUFFIX)


def supply_type(item: SalesFrequency, months: int = SUPPLY_MONTHS) -> SupplyType:
    """MTS or MTO of a product in a C.O.

    >>> supply_type(SalesFrequency("001", "1", 3, "ARROZ")).supply_type
    'MTS'
    >>> supply_type(SalesFrequency("001", "1", 2, "ARROZ")).supply_type
    'MTO'
    >>> supply_type(SalesFrequency("001", "1", 4, "PA1941928424 TALLER")).supply_type
    'MTO'
    """

    if made_to_order_by_description(item.short_description):
        return SupplyType(item.co, item.sku, MTO, item.months_with_sales, True)
    frequency = item.months_with_sales / months if months else 0
    kind = MTS if frequency > MTS_ABOVE else MTO
    return SupplyType(item.co, item.sku, kind, item.months_with_sales, False)


def supply_types(items: Iterable[SalesFrequency], months: int = SUPPLY_MONTHS) -> list[SupplyType]:
    return [supply_type(item, months) for item in items]


def supply_counts(items: Iterable[SupplyType]) -> dict[str, int]:
    counts = dict.fromkeys(SUPPLY_TYPES, 0)
    for item in items:
        counts[item.supply_type] += 1
    return counts


def supplier_reason(supplier_codes: Collection[str], active: Collection[str]) -> str | None:
    """The reason here for what Nivel de servicio de proveedores says (the first by priority
    whose reason is active), or ``None``."""

    for supplier_code, code in SUPPLIER_EQUIVALENCES:
        if supplier_code in supplier_codes and code in active:
            return code
    return None


def automatic_reason(
    candidate: AutomaticCandidate,
    supplier_codes: Collection[str],
    made_to_order: bool,
    active: Collection[str],
) -> tuple[str, str] | None:
    """The automatic reason of a pending line and who it shows as given by, or ``None``.

    Args:
        candidate (AutomaticCandidate): The line.
        supplier_codes (Collection[str]): The reasons (codes) Nivel de servicio de proveedores
            has for the same product, C.O. and month.
        made_to_order (bool): The product is MTO in the line's C.O.
        active (Collection[str]): The codes of the active reasons of the catalog.
    """

    if candidate.low_value and PROMOTIONAL_REASON in active:
        return PROMOTIONAL_REASON, PROMOTIONAL_ACTOR
    code = supplier_reason(supplier_codes, active)
    if code is not None:
        return code, SUPPLIER_ACTOR
    if made_to_order and MADE_TO_ORDER_REASON in active:
        return MADE_TO_ORDER_REASON, MADE_TO_ORDER_ACTOR
    return None


def supply_window(today: date, months: int = SUPPLY_MONTHS) -> tuple[date, date]:
    """The closed months the sales frequency reads: the previous month and the ones before.

    >>> supply_window(date(2026, 12, 18))
    (datetime.date(2026, 8, 1), datetime.date(2026, 11, 30))
    """

    first = today.replace(day=1)
    year, month = divmod(first.year * 12 + first.month - 1 - months, 12)
    return date(year, month + 1, 1), first - timedelta(days=1)


__all__ = [
    "MADE_TO_ORDER_ACTOR",
    "MADE_TO_ORDER_REASON",
    "MADE_TO_ORDER_SUFFIX",
    "MTO",
    "MTS",
    "PROMOTIONAL_ACTOR",
    "PROMOTIONAL_REASON",
    "SUPPLIER_ACTOR",
    "SUPPLIER_EQUIVALENCES",
    "SUPPLIER_OUT_OF_STOCK",
    "SUPPLY_MONTHS",
    "SUPPLY_TYPES",
    "AutomaticCandidate",
    "SalesFrequency",
    "SupplyRun",
    "SupplyType",
    "automatic_reason",
    "made_to_order_by_description",
    "supplier_reason",
    "supply_counts",
    "supply_type",
    "supply_types",
    "supply_window",
]
