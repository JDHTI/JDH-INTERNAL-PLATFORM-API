"""What the margin rules are made of (Ajuste de márgenes, 2026-12-17).

BI sets one margin per channel and commercial supplier, and exceptions by SKU, group,
subcategory or category. The engine (:mod:`.engine`) turns them into each product's margins,
which are written into the product's own margin columns: the quoter, the order validator, the
lists, the supports and the settlements keep reading those columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

# Channels an exception may name; ``None`` on an exception means all three. Market Apartadó
# only takes its supplier's margin: BI left it out of the exceptions.
CHANNELS = ("food", "mayoristas", "masivo_food")
CHANNEL_FIELDS = {
    "food": "margin_list",
    "mayoristas": "margin_wholesale",
    "masivo_food": "margin_mass_food",
}
CHANNEL_LABELS = {
    "food": "Food Service",
    "mayoristas": "Mayoristas",
    "masivo_food": "Masivo Food",
}
MARKET_FIELD = "margin_market"
# Product margin columns the engine writes, in the master's order.
PRODUCT_FIELDS = ("margin_list", "margin_wholesale", "margin_mass_food", MARKET_FIELD)

# What an exception covers, from the most specific: a SKU, then group, subcategory, category.
SCOPES = ("sku", "grupo", "subcategoria", "categoria")
SCOPE_LABELS = {
    "sku": "Referencia",
    "grupo": "Grupo",
    "subcategoria": "Subcategoría",
    "categoria": "Categoría",
}

# ``rules`` values of :class:`ResolvedMargins`.
SUPPLIER_RULE = "proveedor"
EXCEPTION_RULE_PREFIX = "excepcion:"


@dataclass(frozen=True)
class SupplierMargin:
    """The margins of a commercial supplier by channel (fractions, ``0.18`` = 18 %)."""

    supplier_code: str
    supplier_name: str | None
    food: Decimal | None
    mayoristas: Decimal | None
    masivo_food: Decimal | None
    market: Decimal | None
    note: str | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None

    @property
    def is_configured(self) -> bool:
        """A supplier with every margin blank counts as not configured."""

        return any(
            value is not None
            for value in (self.food, self.mayoristas, self.masivo_food, self.market)
        )

    def by_field(self) -> dict[str, Decimal | None]:
        """The margins keyed by product column. Market without its own takes Food Service:
        the supplier's, never an exception's."""

        return {
            "margin_list": self.food,
            "margin_wholesale": self.mayoristas,
            "margin_mass_food": self.masivo_food,
            MARKET_FIELD: self.market if self.market is not None else self.food,
        }


@dataclass(frozen=True)
class MarginException:
    """A margin that replaces the supplier's for some products.

    ``supplier_code`` empty makes it general (any supplier); a ``sku`` exception always has
    one. ``channel`` empty covers Food Service, Mayoristas and Masivo Food.
    """

    id: UUID
    supplier_code: str | None
    scope: str
    value: str
    channel: str | None
    margin: Decimal
    note: str | None
    is_active: bool
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime


@dataclass(frozen=True)
class ProductKey:
    """What the rules read of a product."""

    sku: str
    supplier_code: str | None
    category: str | None
    subcategory: str | None
    group: str | None


@dataclass(frozen=True)
class ResolvedMargins:
    """A product's margins by column and the rule that gave each one.

    ``rules`` holds ``"proveedor"``, ``"excepcion:<id>"`` or ``None`` (no margin).
    """

    values: dict[str, Decimal | None]
    rules: dict[str, str | None]


@dataclass(frozen=True)
class ProductMarginRow:
    """A product as the recompute reads it: its key, state and current margins and rules."""

    key: ProductKey
    is_active: bool
    values: dict[str, Decimal | None]
    rules: dict[str, str | None] | None


@dataclass(frozen=True)
class ExceptionInput:
    """An exception as a manager writes it; ``margin`` is parsed (``0.18``, ``18``, ``18 %``)."""

    supplier_code: str | None
    scope: str
    value: str
    channel: str | None
    margin: object
    note: str | None


# What a list of references does with each one.
SKU_CREATE, SKU_UPDATE, SKU_UNCHANGED = "crear", "actualizar", "sin_cambio"
MAX_SKUS = 1000


@dataclass(frozen=True)
class SkuOutcome:
    """A reference of a list (2026-12-22): what happens to its exception, with the margin it had,
    or why it is left out (``reason``)."""

    sku: str
    action: str | None = None
    previous_margin: Decimal | None = None
    reason: str | None = None


@dataclass(frozen=True)
class SkuExceptionsReport:
    """One condition over many references: each one is its own exception."""

    applied: bool
    items: list[SkuOutcome]
    rejected: list[SkuOutcome]
    recompute: RecomputeReport | None = None

    def count(self, action: str) -> int:
        return sum(1 for item in self.items if item.action == action)


@dataclass(frozen=True)
class RuleChange:
    """One entry of the history: a supplier margin, an exception or a recompute."""

    id: UUID
    entity: str
    ref: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor: str
    at: datetime


@dataclass(frozen=True)
class RecomputeReport:
    """What a recompute did: products read, products whose margins changed (or would change,
    while the rules are not live), and active products whose supplier has no margins.

    ``applied`` is false until BI turns the rules on: nothing is written before that.
    """

    products: int
    changed: int
    without_supplier: int
    applied: bool = True


@dataclass(frozen=True)
class SupplierChange:
    """A supplier whose margins a file changes (``before`` ``None``: a new supplier)."""

    supplier_code: str
    supplier_name: str | None
    before: SupplierMargin | None
    after: SupplierMargin


@dataclass(frozen=True)
class SupplierImportReport:
    """What a supplier margins file does, simulated or applied."""

    applied: bool
    rows_read: int
    changes: list[SupplierChange]
    unchanged: int
    unknown_codes: list[str]
    conflicts: list[str]
    issues: list[str]
    recompute: RecomputeReport | None


@dataclass(frozen=True)
class UnconfiguredSupplier:
    """A supplier with active products and no margins (``supplier_code`` ``None``: products
    without a supplier)."""

    supplier_code: str | None
    supplier_name: str | None
    active_products: int


@dataclass(frozen=True)
class MarginOverview:
    """Everything the screen shows."""

    suppliers: list[SupplierMargin]
    exceptions: list[MarginException]
    unconfigured: list[UnconfiguredSupplier]
    changes: list[RuleChange]
    can_manage: bool
    # False until BI turns the rules on (after loading the suppliers): no product is written.
    is_live: bool = False


def supplier_code_from_label(text: object) -> str | None:
    """``"1 - 3M COLOMBIA S.A."`` -> ``"1"``; ``" 443 "`` -> ``"443"``; blank -> ``None``."""

    if text is None:
        return None
    if isinstance(text, float) and text.is_integer():
        text = int(text)
    code = str(text).split(" - ", 1)[0].strip()
    return code or None
