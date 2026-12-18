"""To whom and to what a support is assigned, in words, and when it is a global support.

A support with an empty field covers everything in that field (:func:`~app.modules.
order_validation.domain.rules.scope_of`). A support typed without its customer or its
reference covers far more than intended: on 2026-12-16 a «Apoyo táctico» of 32,82 % on SKU
10360 lost its NIT and priced every customer of Antioquia. So (BI, 2026-12-18):

- every support says, in a chip, to whom it is assigned (:func:`customer_scope`) and to what
  (:func:`product_scope`);
- a support with no customer (no NIT, no business group) or no reference (no SKU, no category)
  is **global** (:func:`is_global`): creating one asks for an explicit confirmation, in the
  form and in the bulk load (:func:`global_warning`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.modules.supplier_supports.domain.entities import SupportData

# To whom: one primary kind per support, from the most specific to the least.
BRANCH = "sucursal"
CUSTOMER = "cliente"
GROUP = "grupo"
REGIONAL = "regional"
BUSINESS_UNIT = "unidad_negocio"
CHANNEL = "canal"
EVERYONE = "global"
CUSTOMER_SCOPES = (BRANCH, CUSTOMER, GROUP, REGIONAL, BUSINESS_UNIT, CHANNEL, EVERYONE)
# The kinds without a customer: the supports BI audits.
WITHOUT_CUSTOMER = (REGIONAL, BUSINESS_UNIT, CHANNEL, EVERYONE)

# To what.
REFERENCE = "referencia"
CATEGORY = "categoria"
PORTFOLIO = "portafolio"
PRODUCT_SCOPES = (REFERENCE, CATEGORY, PORTFOLIO)

CUSTOMER_SCOPE_LABELS = {
    BRANCH: "Sucursal",
    CUSTOMER: "Cliente",
    GROUP: "Grupo empresarial",
    REGIONAL: "Regional",
    BUSINESS_UNIT: "Unidad de negocio",
    CHANNEL: "Canal",
    EVERYONE: "Global",
}
PRODUCT_SCOPE_LABELS = {
    REFERENCE: "Referencia",
    CATEGORY: "Categoría",
    PORTFOLIO: "Todo el portafolio",
}


@dataclass(frozen=True)
class ScopeTag:
    """A support's assignment: its kind (for filters) and how a chip says it."""

    kind: str
    label: str


def _values(title: str, values: Sequence[str]) -> str:
    return f"{title} {', '.join(values)}"


def _has_customer(data: SupportData) -> bool:
    return bool(data.customer_nit or data.customer_group)


def _has_product(data: SupportData) -> bool:
    return bool(data.product_sku or data.supplier_sku or data.product_category)


def customer_scope(data: SupportData) -> ScopeTag:
    """To whom the support is assigned.

    A NIT-sucursal, a NIT or a business group (a ``group_wide`` copy carries a NIT, and a NIT's
    support carries its customer's group). Without a customer, the regional, business unit and
    channel it is restricted to (the first one present gives the kind; the label lists them
    all); with none, ``global``: every customer.
    """

    if data.customer_nit and data.customer_branch_id and not data.group_wide:
        return ScopeTag(BRANCH, f"Sucursal {data.customer_nit}-{data.customer_branch_id}")
    if data.group_wide or (data.customer_group and not data.customer_nit):
        return ScopeTag(GROUP, f"Grupo {data.customer_group}")
    if data.customer_nit:
        return ScopeTag(CUSTOMER, f"Cliente {data.customer_nit}")
    parts = [
        (REGIONAL, _values("Regional", data.regionals)) if data.regionals else None,
        (BUSINESS_UNIT, _values("Unidad", data.business_units)) if data.business_units else None,
        (CHANNEL, _values("Canal", data.channels)) if data.channels else None,
    ]
    present = [item for item in parts if item is not None]
    warehouse = f" · Bodega {data.warehouse}" if data.warehouse else ""
    if not present:
        return ScopeTag(EVERYONE, f"Global: todos los clientes{warehouse}")
    return ScopeTag(present[0][0], " · ".join(label for _, label in present) + warehouse)


def product_scope(data: SupportData) -> ScopeTag:
    """To what the support is assigned: a reference, a category or the supplier's whole
    portfolio (no SKU and no category)."""

    if data.product_sku or data.supplier_sku:
        return ScopeTag(REFERENCE, f"Ref. {data.product_sku or data.supplier_sku}")
    if data.product_category:
        return ScopeTag(CATEGORY, f"Categoría {data.product_category}")
    if data.commercial_supplier_id is None:
        # A JDH margin exception carries no supplier: it covers every product.
        return ScopeTag(PORTFOLIO, "Todos los productos")
    return ScopeTag(PORTFOLIO, "Todo el portafolio del proveedor")


def is_global(data: SupportData) -> bool:
    """A support with no customer or no reference: it covers far more than one customer's
    product, so creating it needs a confirmation."""

    return not _has_customer(data) or not _has_product(data)


def global_warning(data: SupportData) -> str | None:
    """What a global support covers, for the confirmation; ``None`` for one that is not."""

    if not is_global(data):
        return None
    reasons = []
    if not _has_customer(data):
        whom = customer_scope(data)
        reasons.append(
            "sin cliente: aplica a todos los clientes"
            if whom.kind == EVERYONE
            else f"sin cliente: aplica a todos los clientes de {whom.label}"
        )
    if not _has_product(data):
        reasons.append(f"sin referencia: aplica a {product_scope(data).label.lower()}")
    return "Apoyo global, " + " y ".join(reasons)


__all__ = [
    "CUSTOMER_SCOPES",
    "CUSTOMER_SCOPE_LABELS",
    "PRODUCT_SCOPES",
    "PRODUCT_SCOPE_LABELS",
    "WITHOUT_CUSTOMER",
    "ScopeTag",
    "customer_scope",
    "global_warning",
    "is_global",
    "product_scope",
]
