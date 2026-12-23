"""ODC pendientes and Compras ingresadas: the rules (2026-12-07).

**ODC pendientes** is the photo of ``consumo.ordenes_compra_pendientes``: the approved or partial
purchase order lines (``ODC`` and ``OCI``, no requisitions) with quantity still to arrive.

- **Value** before VAT: (``valor_neto`` − ``valor_impuestos``) × pending ÷ ordered, the line's
  value after discounts. It differs from the gross value in 28 of 5 355 lines.
- **Age** of a line: days since the order (``dias_desde_orden``), in four buckets: 0-15, 16-30,
  31-60 and more than 60.
- **Agreed lead time:** the delivery days of the order's supplier NIT in the operation center,
  from the table Nivel de servicio de proveedores keeps (``supplier_sl_lead_times``). A group's is
  the average weighted by the pending value of its lines that have one.
- **Real lead time:** the days between the order and the warehouse entry (EA) of the entries of
  the last 90 days, averaged by line, in the same group.

**Compras ingresadas** is ``consumo.entradas_compras``: the warehouse entries (``EA-``) minus the
returns to suppliers (``DE-``, negative), before VAT (``valor_subtotal_local``); other documents
(``SB-`` transfers, ``ED-``) stay out. November 2026: entries $27 387 M, returns $502 M.

In both, the operation center is the document's, and the supplier of a line is the commercial
supplier of its reference (``consumo.productos.cod_proveedor``, the same the views print as
«cod - nombre»); the NIT is the legal supplier of the order or the document.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)

BY_SUPPLIER = "proveedor"
BY_NIT = "nit"
BY_CO = "co"
BY_WAREHOUSE = "bodega"
BY_CATEGORY = "categoria"
BY_SUBCATEGORY = "subcategoria"
BY_LINE = "linea"
BY_MANUFACTURER = "fabricante"
BY_ORDER = "orden"
BY_MONTH = "mes"
PRODUCT_DIMENSIONS = (BY_CATEGORY, BY_SUBCATEGORY, BY_LINE, BY_MANUFACTURER)
PENDING_DIMENSIONS = (
    BY_SUPPLIER,
    BY_NIT,
    BY_CO,
    BY_WAREHOUSE,
    *PRODUCT_DIMENSIONS,
    BY_ORDER,
)
ENTRY_DIMENSIONS = (BY_MONTH, BY_SUPPLIER, BY_NIT, BY_CO, BY_WAREHOUSE, *PRODUCT_DIMENSIONS)

# Days since the order: (label, first day, last day or None).
AGE_BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("0-15", 0, 15),
    ("16-30", 16, 30),
    ("31-60", 31, 60),
    ("61+", 61, None),
)
OLD_AFTER_DAYS = 30
PENDING_SORTS = ("value", "days", "order_date", "document", "co", "supplier", "sku")


def bucket_of(days: int) -> str:
    """The age bucket of a line."""

    for label, first, last in AGE_BUCKETS:
        if days >= first and (last is None or days <= last):
            return label
    return AGE_BUCKETS[0][0]


@dataclass(frozen=True)
class Product:
    """What a line knows of its reference."""

    sku: str | None
    description: str | None
    supplier_code: str | None
    supplier: str | None
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None


@dataclass(frozen=True)
class PendingLine:
    """A purchase order line with quantity still to arrive."""

    document: str
    status: str | None
    co: str
    warehouse: str | None
    product: Product
    nit: str | None
    nit_name: str | None
    order_date: date | None
    days: int
    qty_ordered: Decimal
    qty_received: Decimal
    qty_pending: Decimal
    value: Decimal
    value_with_tax: Decimal

    @property
    def bucket(self) -> str:
        return bucket_of(self.days)


@dataclass(frozen=True)
class EntryLead:
    """An entry line of the last days: how long its order took to arrive."""

    co: str
    warehouse: str | None
    document: str | None
    product: Product
    nit: str | None
    days: int


@dataclass(frozen=True)
class PurchaseFilters:
    """What the purchases views narrow by; product values are exact."""

    co: str | None = None
    category: str | None = None
    subcategory: str | None = None
    line: str | None = None
    manufacturer: str | None = None
    supplier: str | None = None
    nit: str | None = None
    # Exact: a warehouse code and a purchase order (``ODC-64102``), to open a row's lines.
    warehouse: str | None = None
    document: str | None = None
    search: str | None = None
    # ODC pendientes: the orders placed between these days (a year or a month, both included).
    ordered_since: date | None = None
    ordered_until: date | None = None


def matches(product: Product, filters: PurchaseFilters) -> bool:
    """Whether a reference passes the product filters."""

    for wanted, value in (
        (filters.category, product.category),
        (filters.subcategory, product.subcategory),
        (filters.line, product.line),
        (filters.manufacturer, product.manufacturer),
        (filters.supplier, product.supplier_code),
    ):
        if wanted is not None and wanted != value:
            return False
    return True


def group_key(
    by: str,
    *,
    co: str | None,
    warehouse: str | None,
    product: Product,
    nit: str | None,
    nit_name: str | None = None,
    document: str | None = None,
) -> tuple[str | None, str | None]:
    """The key and the name of the row a line falls in."""

    if by == BY_SUPPLIER:
        return product.supplier_code, product.supplier
    if by == BY_NIT:
        return nit, nit_name
    if by == BY_CO:
        return co, None
    if by == BY_WAREHOUSE:
        return warehouse, None
    if by == BY_ORDER:
        return document, None
    value = {
        BY_CATEGORY: product.category,
        BY_SUBCATEGORY: product.subcategory,
        BY_LINE: product.line,
        BY_MANUFACTURER: product.manufacturer,
    }[by]
    return value, value


@dataclass(frozen=True)
class Bucket:
    """An age bucket of the pending orders."""

    label: str
    first_day: int
    last_day: int | None
    value: Decimal
    lines: int
    share: Decimal | None


@dataclass(frozen=True)
class PendingGroup:
    """A row of the pending orders, or their total (``key`` ``None``, name «Total»)."""

    key: str | None
    name: str | None
    value: Decimal
    value_with_tax: Decimal
    orders: int
    lines: int
    old_value: Decimal
    oldest_order_date: date | None
    oldest_days: int | None
    agreed_lead_days: Decimal | None
    real_lead_days: Decimal | None


@dataclass(frozen=True)
class EntryGroup:
    """A row of the purchases received, or their total."""

    key: str | None
    name: str | None
    entries: Decimal
    returns: Decimal
    net: Decimal
    documents: int
    orders: int
    references: int
    suppliers: int
    real_lead_days: Decimal | None
