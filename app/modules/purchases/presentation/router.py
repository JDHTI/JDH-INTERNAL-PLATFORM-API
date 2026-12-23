"""Endpoints of ODC pendientes and Compras ingresadas (Ventas e inventarios). Read-only: whoever
reads a view sees it all. The filters' values come from ``GET /inventory/options`` and the
supplier search from ``GET /commercial/suppliers``."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import quote

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.purchases.application.service import (
    MAX_PAGE_SIZE,
    REAL_LEAD_DAYS,
    PurchasesService,
)
from app.modules.purchases.domain.entities import (
    Bucket,
    EntryGroup,
    PendingGroup,
    PendingLine,
    PurchaseFilters,
)
from app.modules.purchases.domain.modules import PENDING_ORDERS, PURCHASES_RECEIVED

router = APIRouter()
_PENDING_GATE = Depends(require_permission(PENDING_ORDERS))
_RECEIVED_GATE = Depends(require_permission(PURCHASES_RECEIVED))
_service = Depends(Provide[ApplicationContainer.v1_container.purchases_service])

PendingBy = Literal[
    "proveedor", "nit", "co", "bodega", "categoria", "subcategoria", "linea", "fabricante", "orden"
]
ReceivedBy = Literal[
    "mes",
    "proveedor",
    "nit",
    "co",
    "bodega",
    "categoria",
    "subcategoria",
    "linea",
    "fabricante",
    "origen",
    "motivo",
]
Origin = Literal["nacional", "importacion", "gastos_importacion", "sobrecostos"]
AgeBucket = Literal["0-15", "16-30", "31-60", "61+"]
PendingSort = Literal["value", "days", "order_date", "document", "co", "supplier", "sku"]
Order = Literal["asc", "desc"]

_CO = Query(default=None, max_length=10, description="Operation center of the document (001)")
_GROUP = Query(default=None, max_length=120)
_MANUFACTURER = Query(default=None, max_length=160)
_SUPPLIER = Query(default=None, max_length=20, description="Commercial supplier code")
_NIT = Query(default=None, max_length=20, description="The order's or document's supplier NIT")
_WAREHOUSE = Query(default=None, max_length=20, description="One warehouse, by code (MDE1)")
_DOCUMENT = Query(
    default=None, max_length=30, description="One purchase order, exactly (ODC-64102)"
)
_SEARCH = Query(
    default=None, max_length=100, description="Supplier, NIT, order or reference (pending only)"
)
_ORIGIN = Query(default=None, description="Purchases received of one origin")
_REASON = Query(
    default=None, max_length=120, description="Purchases received of one reason (desc_motivo)"
)
_PENDING_BY = Query(default="proveedor")
_RECEIVED_BY = Query(default="mes")
_BUCKET = Query(default=None, description="Age of the order: 0-15, 16-30, 31-60 or 61+ days")
_SORT = Query(default="value")
_ORDER = Query(default="desc")
_PAGE = Query(default=1, ge=1)
_SIZE = Query(default=50, ge=1, le=MAX_PAGE_SIZE)
_SINCE = Query(
    default=None, description="First day, YYYY-MM-DD, or month, YYYY-MM (January 1st of this year)"
)
_UNTIL = Query(
    default=None, description="Last day, YYYY-MM-DD, or month, YYYY-MM, as a whole (today)"
)
_YEAR = Query(
    default=None,
    ge=2000,
    description="A whole year: pending orders placed that year; purchases received that year "
    "(this one by default). Wins over since and until",
)
_MONTH = Query(default=None, ge=1, le=12, description="One month of the year (this year's alone)")


class FilterParams:
    """The filters of both views."""

    def __init__(
        self,
        co: str | None = _CO,
        category: str | None = _GROUP,
        subcategory: str | None = _GROUP,
        line: str | None = _GROUP,
        manufacturer: str | None = _MANUFACTURER,
        supplier: str | None = _SUPPLIER,
        nit: str | None = _NIT,
        warehouse: str | None = _WAREHOUSE,
        document: str | None = _DOCUMENT,
        q: str | None = _SEARCH,
        year: int | None = _YEAR,
        month: int | None = _MONTH,
        origin: Origin | None = _ORIGIN,
        reason: str | None = _REASON,
    ) -> None:
        self.year = year
        self.month = month
        self.values = {
            "origin": origin,
            "reason": reason,
            "co": co,
            "category": category,
            "subcategory": subcategory,
            "line": line,
            "manufacturer": manufacturer,
            "supplier": supplier,
            "nit": nit,
            "warehouse": warehouse,
            "document": document,
            "search": q,
        }

    def to_filters(self, service: PurchasesService) -> PurchaseFilters:
        """ODC pendientes: the year and month narrow the orders by the day they were placed."""

        return service.filters(**self.values, year=self.year, month=self.month)

    def received(
        self, service: PurchasesService, since: str | None, until: str | None
    ) -> tuple[PurchaseFilters, date, date]:
        """Compras ingresadas: the filters and the days read, the year and month first."""

        first, last = service.months(since, until, year=self.year, month=self.month)
        return service.filters(**self.values), first, last


_filters = Depends(FilterParams)


# --- Schemas ---


class BucketResponse(BaseModel):
    """An age bucket of the pending orders."""

    label: str
    first_day: int
    last_day: int | None
    value: Decimal = Field(description="Pending value before VAT")
    lines: int
    share: Decimal | None = Field(description="Share of the pending value, 0 to 1")


class PendingGroupResponse(BaseModel):
    """A row of the pending orders, or their total (``key`` null)."""

    key: str | None
    name: str | None
    value: Decimal = Field(description="Pending value before VAT")
    value_with_tax: Decimal
    orders: int
    lines: int
    old_value: Decimal = Field(description="Pending value of the lines older than 30 days")
    oldest_order_date: date | None
    oldest_days: int | None
    agreed_lead_days: Decimal | None = Field(
        description="Agreed delivery days of the supplier NITs, weighted by pending value"
    )
    real_lead_days: Decimal | None = Field(
        description=f"Average days from order to entry of the last {REAL_LEAD_DAYS} days"
    )


class PendingSummaryResponse(BaseModel):
    """The pending purchase orders: age buckets, the rows of a dimension and the total."""

    read_at: datetime = Field(description="When the photo was read from the DWH")
    by: str
    buckets: list[BucketResponse]
    rows: list[PendingGroupResponse]
    total: PendingGroupResponse


class PendingLineResponse(BaseModel):
    """A purchase order line with quantity pending."""

    document: str
    status: str | None
    co: str
    warehouse: str | None
    sku: str | None
    description: str | None
    supplier_code: str | None
    supplier: str | None
    category: str | None
    line: str | None
    nit: str | None
    nit_name: str | None
    order_date: date | None
    days: int
    bucket: str
    qty_ordered: Decimal
    qty_received: Decimal
    qty_pending: Decimal
    value: Decimal = Field(description="Pending value before VAT")
    value_with_tax: Decimal


class PendingPageResponse(BaseModel):
    read_at: datetime
    items: list[PendingLineResponse]
    total: int
    page: int
    size: int


class EntryGroupResponse(BaseModel):
    """A row of the purchases received, or their total (``key`` null)."""

    key: str | None = Field(description="Month YYYY-MM, supplier code, NIT, C.O., warehouse...")
    name: str | None
    entries: Decimal = Field(
        description="Warehouse entries (EA) and imported goods (EAI) before VAT"
    )
    returns: Decimal = Field(description="Returns to suppliers (DE) before VAT, positive")
    net: Decimal = Field(description="Entries minus returns: the total of «compras»")
    imports: Decimal = Field(description="The imported goods, inside entries and net")
    import_costs: Decimal = Field(
        description="The import's other invoices (freight, port, customs, taxes), outside net"
    )
    surcharges: Decimal = Field(description="Purchase cost adjustments (SBC), outside net")
    documents: int = Field(description="Entry documents (EA and EAI of goods)")
    orders: int = Field(description="Purchase orders the national entries came from")
    references: int
    suppliers: int
    real_lead_days: Decimal | None = Field(
        description="Average days from order to entry, national entries"
    )


class ReceivedSummaryResponse(BaseModel):
    """The purchases received of a range of months by a dimension."""

    since: date
    until: date
    data_until: date | None = Field(description="The last day with entries in the DWH")
    by: str
    rows: list[EntryGroupResponse]
    total: EntryGroupResponse


def _bucket(bucket: Bucket) -> BucketResponse:
    return BucketResponse.model_validate(bucket, from_attributes=True)


def _pending_group(row: PendingGroup) -> PendingGroupResponse:
    return PendingGroupResponse.model_validate(row, from_attributes=True)


def _entry_group(row: EntryGroup) -> EntryGroupResponse:
    return EntryGroupResponse.model_validate(row, from_attributes=True)


def _line(line: PendingLine) -> PendingLineResponse:
    product = line.product
    return PendingLineResponse(
        document=line.document,
        status=line.status,
        co=line.co,
        warehouse=line.warehouse,
        sku=product.sku,
        description=product.description,
        supplier_code=product.supplier_code,
        supplier=product.supplier,
        category=product.category,
        line=product.line,
        nit=line.nit,
        nit_name=line.nit_name,
        order_date=line.order_date,
        days=line.days,
        bucket=line.bucket,
        qty_ordered=line.qty_ordered,
        qty_received=line.qty_received,
        qty_pending=line.qty_pending,
        value=line.value,
        value_with_tax=line.value_with_tax,
    )


# --- CSV (`;`, decimal comma, UTF-8 with BOM: Excel in Spanish opens it as is) ---


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("0.01")), "f").replace(".", ",")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _csv(header: Sequence[str], rows: Iterable[Sequence[object]], filename: str) -> Response:
    buffer = io.StringIO()
    buffer.write("﻿")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


_PENDING_HEADER = (
    "Orden",
    "Estado",
    "C.O.",
    "Bodega",
    "Cód. proveedor",
    "Proveedor",
    "NIT",
    "Razón social",
    "Referencia",
    "Descripción",
    "Categoría",
    "Línea",
    "Fecha orden",
    "Días",
    "Cant. ordenada",
    "Cant. recibida",
    "Cant. pendiente",
    "Pendiente antes de IVA",
    "Pendiente con IVA",
)

_RECEIVED_HEADER = (
    "Clave",
    "Nombre",
    "Entradas",
    "Devoluciones",
    "Neto",
    "Importación (mercancía)",
    "Gastos e impuestos de importación",
    "Sobrecostos",
    "Documentos",
    "Órdenes",
    "Referencias",
    "Proveedores",
    "Lead time real (días)",
)


# --- ODC pendientes ---


@router.get(
    "/pending/summary",
    response_model=PendingSummaryResponse,
    dependencies=[_PENDING_GATE],
    summary="Pending purchase orders by age and dimension",
)
@inject
async def pending_summary(
    params: FilterParams = _filters,
    by: PendingBy = _PENDING_BY,
    service: PurchasesService = _service,
) -> PendingSummaryResponse:
    """The value still to arrive before VAT in four age buckets, and by supplier (default), NIT,
    C.O., warehouse, category, subcategory, line, manufacturer or order: orders, lines, value
    older than 30 days, the oldest order and the agreed and real lead times."""

    result = await service.pending(params.to_filters(service), by)
    return PendingSummaryResponse(
        read_at=result.read_at,
        by=result.by,
        buckets=[_bucket(bucket) for bucket in result.buckets],
        rows=[_pending_group(row) for row in result.rows],
        total=_pending_group(result.total),
    )


@router.get(
    "/pending/lines",
    response_model=PendingPageResponse,
    dependencies=[_PENDING_GATE],
    summary="Pending purchase order lines",
)
@inject
async def pending_lines(
    params: FilterParams = _filters,
    bucket: AgeBucket | None = _BUCKET,
    sort: PendingSort = _SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: PurchasesService = _service,
) -> PendingPageResponse:
    """The pending lines of the filters, a page at a time."""

    result = await service.pending_lines(
        params.to_filters(service), bucket=bucket, sort=sort, order=order, page=page, size=size
    )
    return PendingPageResponse(
        read_at=result.read_at,
        items=[_line(line) for line in result.items],
        total=result.total,
        page=page,
        size=size,
    )


@router.get(
    "/pending/export",
    dependencies=[_PENDING_GATE],
    summary="Pending purchase order lines as CSV",
    responses={200: {"content": {"text/csv": {}}}},
)
@inject
async def pending_export(
    params: FilterParams = _filters,
    service: PurchasesService = _service,
) -> Response:
    """Every pending line of the filters, oldest first (`;`, UTF-8 with BOM)."""

    lines, read_at = await service.pending_export(params.to_filters(service))
    rows = (
        (
            line.document,
            line.status,
            line.co,
            line.warehouse,
            line.product.supplier_code,
            line.product.supplier,
            line.nit,
            line.nit_name,
            line.product.sku,
            line.product.description,
            line.product.category,
            line.product.line,
            line.order_date,
            line.days,
            line.qty_ordered,
            line.qty_received,
            line.qty_pending,
            line.value,
            line.value_with_tax,
        )
        for line in lines
    )
    return _csv(_PENDING_HEADER, rows, f"odc-pendientes-{read_at.date().isoformat()}.csv")


# --- Compras ingresadas ---


@router.get(
    "/received/summary",
    response_model=ReceivedSummaryResponse,
    dependencies=[_RECEIVED_GATE],
    summary="Purchases received by dimension",
)
@inject
async def received_summary(
    params: FilterParams = _filters,
    by: ReceivedBy = _RECEIVED_BY,
    since: str | None = _SINCE,
    until: str | None = _UNTIL,
    service: PurchasesService = _service,
) -> ReceivedSummaryResponse:
    """The national entries and the imported goods minus the returns to suppliers, before VAT,
    of a year or a month by month (default), supplier, NIT, C.O., warehouse, category,
    subcategory, line, manufacturer, origin or reason, with the total: documents, orders,
    references, suppliers and the real lead time. The import's costs and the surcharges come
    apart, outside the net. The search ``q`` does not apply here."""

    filters, first, last = params.received(service, since, until)
    result = await service.received(filters, first, last, by)
    return ReceivedSummaryResponse(
        since=result.since,
        until=result.until,
        data_until=result.data_until,
        by=result.by,
        rows=[_entry_group(row) for row in result.rows],
        total=_entry_group(result.total),
    )


@router.get(
    "/received/export",
    dependencies=[_RECEIVED_GATE],
    summary="Purchases received by dimension as CSV",
    responses={200: {"content": {"text/csv": {}}}},
)
@inject
async def received_export(
    params: FilterParams = _filters,
    by: ReceivedBy = _RECEIVED_BY,
    since: str | None = _SINCE,
    until: str | None = _UNTIL,
    service: PurchasesService = _service,
) -> Response:
    """The rows of the breakdown and the total (`;`, UTF-8 with BOM)."""

    filters, first, last = params.received(service, since, until)
    result = await service.received(filters, first, last, by)
    rows = (
        (
            row.key,
            row.name,
            row.entries,
            row.returns,
            row.net,
            row.imports,
            row.import_costs,
            row.surcharges,
            row.documents,
            row.orders,
            row.references,
            row.suppliers,
            row.real_lead_days,
        )
        for row in [*result.rows, result.total]
    )
    filename = f"compras-ingresadas-{by}-{first:%Y-%m}-a-{last:%Y-%m}.csv"
    return _csv(_RECEIVED_HEADER, rows, filename)


__all__ = ["router"]
