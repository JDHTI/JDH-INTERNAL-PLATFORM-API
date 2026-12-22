"""Seguimiento de ventas (2026-12-21): the month's sales grouped by the fields each person picks.

- **Fields:** of the sale, the customer, the rep, the supplier and the product. Any of them is a
  level (up to :data:`MAX_LEVELS`, in any order) or a filter.
- **Cuts:** the budget's (:mod:`periods`): the month, the three before and the same month last
  year. Sale and margin follow the budget's rules (:mod:`rules`).
- **Counts:** references, customer branches and suppliers with a positive net sale in the cut, as
  the budget counts its customers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from app.modules.commercial_budget.domain.rules import margin

ZERO = Decimal(0)
_RATIO = Decimal("0.000001")
_MONEY = Decimal("0.01")
MAX_LEVELS = 3
MAX_ROWS = 200
# How a value the masters do not have reads; its value is blank.
NO_DATA = "(sin dato)"

# Who had each customer: today's rep (an open month), the one frozen with the close, or the
# picture of a month closed before this module (its own customers; today's rep for the rest).
TODAY = "hoy"
FROZEN = "congelada"
PICTURE = "foto"


@dataclass(frozen=True)
class Field:
    """A field to group or filter by."""

    key: str
    label: str
    group: str


FIELDS: dict[str, Field] = {
    item.key: item
    for item in (
        Field("co", "C.O.", "Venta"),
        Field("cliente", "Cliente", "Cliente"),
        Field("sucursal", "Sucursal", "Cliente"),
        Field("canal", "Canal", "Cliente"),
        Field("unidad_negocio", "Unidad de negocio", "Cliente"),
        Field("grupo_empresarial", "Grupo empresarial", "Cliente"),
        Field("ciudad", "Ciudad", "Cliente"),
        Field("departamento", "Departamento", "Cliente"),
        Field("zona_logistica", "Zona logística", "Cliente"),
        Field("vendedor", "Vendedor", "Vendedor"),
        Field("equipo", "Equipo", "Vendedor"),
        Field("regional", "Regional", "Vendedor"),
        Field("proveedor", "Proveedor", "Proveedor"),
        Field("producto", "Producto", "Producto"),
        Field("categoria", "Categoría", "Producto"),
        Field("subcategoria", "Subcategoría", "Producto"),
        Field("linea", "Línea", "Producto"),
        Field("sublinea", "Sublínea", "Producto"),
        Field("grupo", "Grupo", "Producto"),
        Field("marca", "Marca", "Producto"),
    )
}
# The fields of the rep: the budget's own rows answer them.
REP_FIELDS = ("vendedor", "equipo", "regional")

SORTS = (
    "net",
    "last_year_net",
    "variation",
    "margin",
    "last_year_margin",
    "average_net",
    "quantity",
    "references",
    "customers",
    "suppliers",
    "label",
)


@dataclass(frozen=True)
class Measures:
    """The figures of a row. ``customers`` are customer branches, as in the budget."""

    net: Decimal = ZERO
    last_year_net: Decimal = ZERO
    # net / last year − 1 (``None`` without a sale last year).
    variation: Decimal | None = None
    margin: Decimal | None = None
    last_year_margin: Decimal | None = None
    # The three months before ÷ the ones the row sold.
    average_net: Decimal = ZERO
    average_months: int = 0
    quantity: Decimal = ZERO
    last_year_quantity: Decimal = ZERO
    references: int = 0
    last_year_references: int = 0
    customers: int = 0
    last_year_customers: int = 0
    suppliers: int = 0
    last_year_suppliers: int = 0


@dataclass(frozen=True)
class Sums:
    """What the database adds up for a row, before the ratios."""

    net: Decimal = ZERO
    cost: Decimal = ZERO
    quantity: Decimal = ZERO
    last_year_net: Decimal = ZERO
    last_year_cost: Decimal = ZERO
    last_year_quantity: Decimal = ZERO
    # The sale of each of the three months before.
    previous: tuple[Decimal, ...] = ()
    references: int = 0
    last_year_references: int = 0
    customers: int = 0
    last_year_customers: int = 0
    suppliers: int = 0
    last_year_suppliers: int = 0


def variation(net: Decimal, last_year: Decimal) -> Decimal | None:
    """Sale / last year's − 1; ``None`` when last year did not sell (or only returned)."""

    if last_year <= 0:
        return None
    return (net / last_year - 1).quantize(_RATIO)


def measures(sums: Sums) -> Measures:
    """The figures of a row from its sums."""

    sold = [item for item in sums.previous if item != 0]
    average = (sum(sold, ZERO) / len(sold)).quantize(_MONEY) if sold else ZERO
    return Measures(
        net=sums.net,
        last_year_net=sums.last_year_net,
        variation=variation(sums.net, sums.last_year_net),
        margin=margin(sums.net, sums.cost),
        last_year_margin=margin(sums.last_year_net, sums.last_year_cost),
        average_net=average,
        average_months=len(sold),
        quantity=sums.quantity,
        last_year_quantity=sums.last_year_quantity,
        references=sums.references,
        last_year_references=sums.last_year_references,
        customers=sums.customers,
        last_year_customers=sums.last_year_customers,
        suppliers=sums.suppliers,
        last_year_suppliers=sums.last_year_suppliers,
    )


@dataclass(frozen=True)
class TrackedRep:
    """A rep of the budget's board: only the sales of these reps are read."""

    code: str
    name: str | None
    team: str | None = None
    regional: str | None = None


@dataclass(frozen=True)
class LineQuery:
    """Which lines a question reads: the month's cuts of some reps' customers, filtered.

    ``filters`` takes several values per field (blank is «(sin dato)»); the rep's fields are
    already answered by ``reps``.
    """

    period: str
    assignment: str
    reps: Sequence[TrackedRep]
    filters: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class LevelRow:
    value: str
    label: str
    measures: Measures


@dataclass(frozen=True)
class FieldValue:
    """A value to filter by, with its sale in the month."""

    value: str
    label: str
    net: Decimal


__all__ = [
    "FIELDS",
    "FROZEN",
    "MAX_LEVELS",
    "MAX_ROWS",
    "NO_DATA",
    "PICTURE",
    "REP_FIELDS",
    "SORTS",
    "TODAY",
    "Field",
    "FieldValue",
    "LevelRow",
    "LineQuery",
    "Measures",
    "Sums",
    "TrackedRep",
    "measures",
    "variation",
]
