"""Entities of the commercial masters (suppliers, customers, products)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID

_NON_DIGITS = re.compile(r"\D+")


def clean_nit(value: object) -> str | None:
    """Digits of a NIT with no check digit separator, or ``None`` when blank.

    The warehouse stores NITs without verification digit; workbook cells carry
    spaces, NBSP, dots, dashes, floats (``800116299.0``) and sometimes the check
    digit. Only digits are kept; callers decide about the check digit.
    """

    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    digits = _NON_DIGITS.sub("", text)
    return digits or None


_CHECK_DIGIT_SUFFIX = re.compile(r"-\s*\d\s*$")


def nit_search_prefix(value: str | None) -> str | None:
    """The digits of a NIT typed to search by its start, or ``None`` when it has none.

    Dots and spaces are dropped, and so is a check digit separated by a dash
    (``800.116.299-1`` → ``800116299``): the warehouse stores NITs without it. Bare digits are
    kept as typed, without guessing a check digit.
    """

    if not value:
        return None
    return clean_nit(_CHECK_DIGIT_SUFFIX.sub("", value)) or clean_nit(value)


_DV_WEIGHTS = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)


def nit_check_digit(digits: str) -> str:
    """The DIAN verification digit of a NIT (digits only, without the digit itself)."""

    total = sum(
        int(digit) * weight for digit, weight in zip(reversed(digits), _DV_WEIGHTS, strict=False)
    )
    rest = total % 11
    return str(rest if rest < 2 else 11 - rest)


@dataclass(frozen=True)
class Page[T]:
    """One page of results."""

    items: list[T]
    total: int
    page: int
    size: int


@dataclass(frozen=True)
class CommercialSupplierNit:
    """A legal NIT a commercial supplier is bought from."""

    nit: str
    product_links: int
    is_primary: bool
    confirmed: bool


@dataclass(frozen=True)
class CommercialSupplier:
    """ERP supplier code that groups products (``Cod. Proveedor``)."""

    id: UUID
    code: str
    name: str
    is_active: bool
    product_count: int
    active_product_count: int
    synced_at: datetime | None
    nits: list[CommercialSupplierNit] = field(default_factory=list)


@dataclass(frozen=True)
class CommercialSupplierColumnFilters:
    """The commercial supplier master's filters by column, typed in the table header
    (2026-12-21).

    ``None`` is no filter. ``code`` is the start of the code (the exact code comes first),
    ``name`` every word in any order (accents ignored) and ``nit_prefix`` the start of one of
    its NITs (normalized with :func:`nit_search_prefix`; a supplier with that exact NIT comes
    first).
    """

    code: str | None = None
    name: str | None = None
    nit_prefix: str | None = None


@dataclass(frozen=True)
class LegalSupplier:
    """Legal supplier by branch."""

    id: UUID
    nit: str
    branch_id: str | None
    legal_name: str | None
    branch_name: str | None
    supplier_class: str | None
    supplier_type: str | None
    city: str | None
    payment_condition: str | None
    state: str | None
    branch_state: str | None
    is_active: bool


@dataclass(frozen=True)
class LegalSupplierColumnFilters:
    """The legal supplier master's filters by column, typed in the table header (2026-12-21).

    ``None`` is no filter. ``nit_prefix`` is the start of the NIT (normalized with
    :func:`nit_search_prefix`; the exact NIT comes first), ``legal_name`` every word in any
    order (accents ignored).
    """

    nit_prefix: str | None = None
    legal_name: str | None = None


@dataclass(frozen=True)
class Customer:
    """Client by branch."""

    id: UUID
    nit: str
    branch_id: str | None
    legal_name: str | None
    branch_name: str | None
    establishment_name: str | None
    channel: str | None
    business_unit: str | None
    business_group: str | None
    billing_center: str | None
    logistics_zone: str | None
    department: str | None
    city: str | None
    salesperson_name: str | None
    state: str | None
    branch_state: str | None
    is_active: bool


@dataclass(frozen=True)
class CustomerColumnFilters:
    """The customer master's filters by column, typed in the table header (2026-12-21).

    ``None`` is no filter. ``nit_prefix`` is the start of the NIT (normalized with
    :func:`nit_search_prefix`; the exact NIT comes first); the names are every word in any
    order, accents ignored. The salesperson column uses the ``salesperson`` filter.
    """

    nit_prefix: str | None = None
    legal_name: str | None = None
    branch_name: str | None = None
    establishment_name: str | None = None


@dataclass(frozen=True)
class ProductMargins:
    """Margins of a product by channel, as fractions (0.18 = 18 %).

    ``None`` means no margin is defined for that channel (the margin master writes 0).
    ``employee`` is the margin of the JDH employee price list, not a channel: it does not
    count for :attr:`defined`.
    """

    list: Decimal | None = None
    wholesale: Decimal | None = None
    mass_food: Decimal | None = None
    market: Decimal | None = None
    employee: Decimal | None = None
    notes: str | None = None
    source: str | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None
    # The rule of Ajuste de márgenes behind each channel margin (2026-12-17), by column.
    rules: dict[str, str | None] | None = None

    @property
    def defined(self) -> bool:
        """Whether at least one channel has a margin."""

        return any(
            value is not None for value in (self.list, self.wholesale, self.mass_food, self.market)
        )


@dataclass(frozen=True)
class Product:
    """Product; ``sku`` is the JDH reference."""

    id: UUID
    sku: str
    supplier_sku: str | None
    description: str | None
    state: str | None
    is_active: bool
    commercial_supplier_code: str | None
    manufacturer: str | None
    brand: str | None
    category: str | None
    subcategory: str | None
    product_line: str | None
    pack_factor: Decimal | None
    inventory_unit: str | None
    main_barcode: str | None
    product_subline: str | None = None
    product_group: str | None = None
    margins: ProductMargins = field(default_factory=ProductMargins)
    liquor_tax: Decimal | None = None
    liquor_tax_coast: Decimal | None = None
    liquor_tax_group: str | None = None
    # Sales VAT in percentage points (19, 5, 0), as the warehouse gives it.
    sales_vat_pct: Decimal | None = None
    # Name of the commercial supplier of ``commercial_supplier_code``; ``None`` when unknown.
    commercial_supplier_name: str | None = None


@dataclass(frozen=True)
class ProductColumnFilters:
    """The product master's filters by column, typed in the table header (2026-12-21).

    ``None`` is no filter. ``sku``, ``supplier_sku`` and ``barcode`` (``main_barcode``) are the
    start of the value, ``description`` every word in any order (accents ignored). With
    ``sku`` the product whose reference is that text comes first.
    """

    sku: str | None = None
    description: str | None = None
    supplier_sku: str | None = None
    barcode: str | None = None


@dataclass(frozen=True)
class ProductSupplierOption:
    """A commercial supplier present in the products, for the product master's dropdown."""

    code: str
    name: str | None


@dataclass(frozen=True)
class ProductFilterOptions:
    """What the product master's dropdowns offer: suppliers and categories of the products."""

    suppliers: list[ProductSupplierOption]
    categories: list[str]


@dataclass(frozen=True)
class BillingCenterOption:
    """A C.O. de facturación of the customers: its code and name."""

    code: str
    name: str | None


@dataclass(frozen=True)
class CustomerFilterOptions:
    """What the customer master's dropdowns offer: channels and C.O. de facturación."""

    channels: list[str]
    billing_centers: list[BillingCenterOption]


@dataclass(frozen=True)
class ProductRef:
    """The few product fields a support needs to link and display."""

    id: UUID
    sku: str
    description: str | None
    brand: str | None
    commercial_supplier_code: str | None
    is_active: bool
    pack_factor: Decimal | None = None
    avg_unit_cost: Decimal | None = None
    # The supplier's own code of the product (the product master's).
    supplier_sku: str | None = None


@dataclass(frozen=True)
class CustomerRef:
    """What a support takes from the customer master for one NIT (all its branches)."""

    nit: str
    name: str
    business_group: str | None = None
    # Branch ids as the master writes them (``001``).
    branches: tuple[str, ...] = ()


@dataclass(frozen=True)
class TargetMargin:
    """A product's optimal margin on a customer's margin list (the quoter's target)."""

    sku: str
    description: str | None
    commercial_supplier_code: str | None
    # ``margin_list``, ``margin_wholesale``, ``margin_mass_food`` or ``margin_market``.
    margin_field: str
    # ``None`` when the product has no margin on that list.
    margin_pct: Decimal | None
    unit: str | None = None


@dataclass(frozen=True)
class SupplierProductCode:
    """A supplier's own SKU for a JDH product."""

    commercial_supplier_code: str
    supplier_sku: str
    product_sku: str
    pack_factor: Decimal | None = None
    kg_per_unit: Decimal | None = None
    notes: str | None = None


@dataclass(frozen=True)
class SyncReport:
    """Counts of one master sync."""

    master: str
    read: int
    upserted: int
    deactivated: int
    started_at: datetime
    finished_at: datetime
    extra: dict[str, int] = field(default_factory=dict)
