"""Supplier novelties: what a returned «MAESTRA» says beyond the increases (2026-11-30).

Two kinds, kept apart from the increase requests so a workbook never stops on them:

- **referencia_inactiva**: a row of a reference that is not an active product of the supplier
  in SIESA (inactive in JDH, of another supplier, or unknown). Its description comes from SIESA
  (or the workbook): the list of references JDH decoded.
- **novedad_proveedor**: a row the supplier marked in «OBSERVACIONES» (``DESCONTINUADO``,
  ``CAMBIO_DE_REFERENCIA``, ``DUPLICADO``), usually with a new cost of 0. It is what Comercial
  is told and what the ordering and e-commerce platforms read to stop offering the product.

One row per supplier, reference and kind: a later workbook that reports it again refreshes it
(last observation, description and request) and counts the times.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

INACTIVE = "referencia_inactiva"
SUPPLIER = "novedad_proveedor"
KINDS = (INACTIVE, SUPPLIER)
KIND_LABELS = {INACTIVE: "Referencia inactiva en JDH", SUPPLIER: "Novedad del proveedor"}

# The state of an inactive reference in SIESA.
STATE_INACTIVE = "Inactivo"
STATE_OTHER_SUPPLIER = "De otro proveedor"
STATE_UNKNOWN = "No existe en SIESA"

MAX_PAGE_SIZE = 200
MAX_NOTICE_NOVELTIES = 2000


@dataclass(frozen=True)
class SupplierNotice:
    """A row of the workbook the supplier marked in «OBSERVACIONES»."""

    row_number: int
    sku: str
    description: str | None
    observation: str


@dataclass(frozen=True)
class ProductInfo:
    """What SIESA says of a reference, whatever its state or supplier."""

    sku: str
    description: str | None
    active: bool
    supplier_code: str | None


@dataclass(frozen=True)
class NoveltyDraft:
    """A novelty found in a workbook, before it is kept."""

    sku: str
    kind: str
    description: str | None
    observation: str | None
    item_state: str | None
    row_number: int | None


@dataclass(frozen=True)
class SupplierNovelty:
    """A kept supplier novelty."""

    id: UUID
    supplier_code: str
    supplier_name: str | None
    sku: str
    kind: str
    description: str | None
    observation: str | None
    item_state: str | None
    # The request of the last workbook that reported it (``None`` when it loaded no increase).
    request_id: UUID | None
    file_name: str | None
    row_number: int | None
    first_reported_on: date
    last_reported_on: date
    times_reported: int
    reported_by: str
    updated_at: datetime


@dataclass(frozen=True)
class SupplierNoveltyFilters:
    supplier: str | None = None
    kind: str | None = None
    # ``DESCONTINUADO`` … (the supplier's observation).
    observation: str | None = None
    # Reference or description.
    q: str | None = None
    since: date | None = None
    until: date | None = None


@dataclass(frozen=True)
class SupplierNoveltyPage:
    items: tuple[SupplierNovelty, ...]
    total: int
    page: int
    size: int
    # By kind, of the whole filter but the kind.
    counts: dict[str, int] = field(default_factory=dict)


def item_state(info: ProductInfo | None, supplier_code: str) -> str:
    """Why a reference is not an active product of the supplier."""

    if info is None:
        return STATE_UNKNOWN
    if not info.active:
        return STATE_INACTIVE
    if info.supplier_code and info.supplier_code != supplier_code:
        return STATE_OTHER_SUPPLIER
    return STATE_INACTIVE


__all__ = [
    "INACTIVE",
    "KINDS",
    "KIND_LABELS",
    "MAX_NOTICE_NOVELTIES",
    "MAX_PAGE_SIZE",
    "STATE_INACTIVE",
    "STATE_OTHER_SUPPLIER",
    "STATE_UNKNOWN",
    "SUPPLIER",
    "NoveltyDraft",
    "ProductInfo",
    "SupplierNotice",
    "SupplierNovelty",
    "SupplierNoveltyFilters",
    "SupplierNoveltyPage",
    "item_state",
]
