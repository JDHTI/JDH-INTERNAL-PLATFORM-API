"""Endpoints of Nivel de servicio de proveedores (Abastecimiento): the lines of the fulfilled
purchase orders with their reasons and original orders, the late orders, the reasons and the
suppliers' delivery times."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.core.errors import InvalidInputError
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.supplier_service_level.application.service import (
    MAX_LINES_AT_ONCE,
    MAX_ORDERS_AT_ONCE,
    MAX_PAGE_SIZE,
    SupplierServiceLevelService,
)
from app.modules.supplier_service_level.domain.entities import (
    DIMENSION_FILTERS,
    WITHOUT_REASON,
    DashboardGroup,
    LeadTime,
    LineFilters,
    LineRow,
    OrderFilters,
    OrderGroup,
    OtifTotals,
    Reason,
    Totals,
    order_document,
)
from app.modules.supplier_service_level.domain.modules import (
    DELIVERY_NOVELTIES,
    SUPPLIER_DASHBOARD,
    SUPPLIER_SERVICE_LEVEL,
)
from app.modules.supplier_service_level.infrastructure.lead_time_file import (
    read_lead_time_workbook,
)

router = APIRouter()
_LEVEL_GATE = Depends(require_permission(SUPPLIER_SERVICE_LEVEL))
_EITHER_GATE = Depends(require_permission(SUPPLIER_SERVICE_LEVEL, DELIVERY_NOVELTIES))
# The dashboard, its options and the reasons: any of the three views.
_ANY_GATE = Depends(
    require_permission(SUPPLIER_SERVICE_LEVEL, DELIVERY_NOVELTIES, SUPPLIER_DASHBOARD)
)
_service = Depends(Provide[ApplicationContainer.v1_container.supplier_service_level_service])
_principal = Depends(get_current_principal)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

ReasonKind = Literal["incumplimiento", "faltante"]
Status = Literal["cumplida", "incumplida", "sin_entrada", "sin_tiempo"]
LineSort = Literal[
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
]
OrderSort = Literal[
    "late_lines", "late_value", "value", "order_date", "entry_date", "document", "co", "supplier"
]
Order = Literal["asc", "desc"]
ClassFilter = Literal["A", "B", "C", "D"]
Dimension = Literal[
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
]
GroupSort = Literal[
    "value", "value_pending", "lines", "orders", "on_time", "in_full", "otif", "name", "key"
]
_SKU = Query(default=None, max_length=40, description="One reference, exactly")
_SUPPLIER_CLASS = Query(default=None, description="ABCD class of the supplier in the period")
_ITEM_CLASS = Query(default=None, description="ABCD class of the reference in the period")
_DELAY_RESPONSIBLE = Query(default=None, max_length=60, description="Who answers for the delay")
_SHORTAGE_RESPONSIBLE = Query(
    default=None, max_length=60, description="Who answers for the shortage"
)
_DIMENSION = Query()
_GROUP_SORT = Query(default="value")

_SINCE = Query(default=None, description="First day the orders were fulfilled (YYYY-MM-DD)")
_UNTIL = Query(default=None, description="Last day the orders were fulfilled (YYYY-MM-DD)")
_CO = Query(default=None, max_length=20, description="Operation center code (001)")
_SUPPLIER = Query(default=None, max_length=20, description="The order's supplier NIT")
_DOCUMENT = Query(default=None, max_length=30, description="One order, exactly (ODC-35123)")
_DOCUMENT_PART = Query(default=None, max_length=30, description="Part of the order number")
_SEARCH = Query(default=None, max_length=100, description="Reference, description or order")
_STATUS = Query(default=None, description="cumplida, incumplida, sin_entrada or sin_tiempo")
_DELAY_REASON = Query(
    default=None, description="Delay reason id, or «none» for the late lines without one"
)
_SHORTAGE_REASON = Query(
    default=None, description="Shortage reason id, or «none» for the short lines without one"
)
_PENDING = Query(default=None, description="true: only lines with quantity pending")
_REVIEW = Query(default=False, description="Only the lines whose order date is to review")
_WITHOUT_REASON = Query(default=False, description="Only orders with late lines without reason")
_KIND = Query(default=None)
_INACTIVE = Query(default=False)
_ORDER = Query(default="desc")
_PAGE = Query(default=1, ge=1)
_SIZE = Query(default=50, ge=1, le=MAX_PAGE_SIZE)
_LINE_SORT = Query(default="days_late")
_ORDER_SORT = Query(default="late_lines")
_REPLACE = Query(default=False, description="true: the workbook replaces every delivery time")
_LT_CO = Query(default=None, max_length=20)
_LT_SEARCH = Query(default=None, max_length=100, description="NIT or supplier name")


# --- Schemas ---


class ModuleAccessResponse(BaseModel):
    can_read: bool
    can_manage: bool


class PermissionsResponse(BaseModel):
    modules: dict[str, ModuleAccessResponse]
    # Reasons, observations, original orders, the catalog and the delivery times.
    can_manage: bool
    # Give reasons of delay to whole orders.
    can_manage_novelties: bool


class ReasonResponse(BaseModel):
    id: UUID
    # ``incumplimiento`` (delivery time) or ``faltante`` (quantity).
    kind: str
    code: str
    name: str
    responsible: str
    is_active: bool
    sort_order: int


class ReasonCreate(BaseModel):
    kind: ReasonKind
    name: str = Field(min_length=1, max_length=120)
    responsible: str = Field(min_length=1, max_length=60)


class ReasonPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    responsible: str | None = Field(default=None, max_length=60)
    is_active: bool | None = None


class ReasonBrief(BaseModel):
    id: UUID
    name: str
    responsible: str


class KpisResponse(BaseModel):
    """The three cards. ``lines_ratio`` = on time / lines; ``value_ratio`` = 1 − pending /
    value (fractions, ``null`` without lines or value)."""

    lines: int
    on_time: int
    late: int
    no_entry: int
    no_lead_time: int
    lines_ratio: Decimal | None
    lines_pending: int
    late_without_reason: int
    pending_without_reason: int
    value: Decimal
    value_pending: Decimal
    value_received: Decimal
    value_ratio: Decimal | None
    dates_automatic: int
    dates_manual: int
    dates_to_review: int


class LineResponse(BaseModel):
    """A line of a fulfilled purchase order with its delivery and what the platform adds."""

    line_key: str
    co: str
    document: str
    order_date: date
    # «Fecha orden original»: the date that counts (manual, automatic or the order's).
    effective_date: date
    # ``pedido``, ``automatica``, ``manual`` or ``por_revisar``.
    date_source: str
    original_document: str | None
    # The order's «Docto. referencia» in SIESA.
    reference: str | None
    fulfilled_at: datetime | None
    fulfilled_on: date
    expected_on: date | None
    # «Fecha entrega real»: the first and the last purchase entry.
    first_entry_on: date | None
    last_entry_on: date | None
    entry_documents: str | None
    deadline: date | None
    lead_days: int | None
    delivery_type: str | None
    # ``cumplida``, ``incumplida``, ``sin_entrada`` or ``sin_tiempo``.
    status: str
    days_late: int | None
    warehouse: str | None
    sku: str
    description: str | None
    supplier_label: str | None
    supplier_nit: str | None
    supplier_name: str | None
    qty_ordered: Decimal
    qty_received: Decimal
    qty_pending: Decimal
    unit_price: Decimal
    value_ordered: Decimal
    value_pending: Decimal
    is_pending: bool
    delay_reason: ReasonBrief | None
    delay_by: str | None
    delay_at: datetime | None
    shortage_reason: ReasonBrief | None
    shortage_by: str | None
    shortage_at: datetime | None
    note: str | None
    note_by: str | None
    note_at: datetime | None


class LinesPageResponse(BaseModel):
    items: list[LineResponse]
    total: int
    page: int
    size: int
    since: date
    until: date
    kpis: KpisResponse
    as_of: datetime | None


class LineReasonAssignment(BaseModel):
    kind: ReasonKind
    line_keys: list[str] = Field(min_length=1, max_length=MAX_LINES_AT_ONCE)
    # ``null`` takes the reason away.
    reason_id: UUID | None


class AssignedResponse(BaseModel):
    updated: int
    items: list[LineResponse]


class NoteBody(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class OriginalOrderBody(BaseModel):
    co: str = Field(min_length=1, max_length=20)
    document: str = Field(min_length=1, max_length=30)
    # ``ODC-35123`` or ``35123``; ``null`` takes the correction away.
    original: str | None = Field(default=None, max_length=30)
    # When the number exists in several C.O.
    original_co: str | None = Field(default=None, max_length=20)


class CorrectionResponse(BaseModel):
    original_co: str
    original_document: str
    original_date: date
    corrected_by: str
    corrected_at: datetime


class OriginalOrderResponse(BaseModel):
    co: str
    document: str
    correction: CorrectionResponse | None
    # Every line of the order, with the date that counts now.
    items: list[LineResponse]


class OrderResponse(BaseModel):
    """A fulfilled order with late lines (C.O. + supplier + order)."""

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
    # «Fecha entrega real» of the late lines: from the first to the last entry.
    first_entry_on: date | None
    last_entry_on: date | None
    # The reason when every late line has the same one.
    reason: ReasonBrief | None
    mixed_reasons: bool


class OrdersPageResponse(BaseModel):
    items: list[OrderResponse]
    total: int
    page: int
    size: int
    since: date
    until: date
    kpis: KpisResponse
    as_of: datetime | None


class OrderKey(BaseModel):
    co: str = Field(min_length=1, max_length=20)
    document: str = Field(min_length=1, max_length=30)


class OrderReasonAssignment(BaseModel):
    orders: list[OrderKey] = Field(min_length=1, max_length=MAX_ORDERS_AT_ONCE)
    # A reason of ``incumplimiento``; ``null`` takes it away.
    reason_id: UUID | None


class OrderAssignedResponse(BaseModel):
    # The late lines that took the reason.
    updated: int


class LeadTimeBody(BaseModel):
    co: str = Field(min_length=1, max_length=20)
    nit: str = Field(min_length=1, max_length=20)
    supplier_name: str | None = Field(default=None, max_length=200)
    days: int | None = Field(default=None, ge=0, le=365)
    delivery_type: Literal["DIRECTA", "INDIRECTA", "TRASLADO"] | None = None


class LeadTimeResponse(BaseModel):
    co: str
    nit: str
    supplier_name: str | None
    days: int | None
    delivery_type: str | None
    updated_by: str | None
    updated_at: datetime | None


class LeadTimePageResponse(BaseModel):
    items: list[LeadTimeResponse]
    total: int
    page: int
    size: int


class LeadTimeUploadResponse(BaseModel):
    saved: int
    replaced: bool
    # Rows not taken, «Fila 12: …».
    problems: list[str]


class Choice(BaseModel):
    code: str
    name: str


class OtifResponse(BaseModel):
    """The sums of the dashboard's cards. Fractions (0 to 1, ``null`` with nothing to divide):

    - Cantidades: ``qty_ratio`` = received / asked.
    - Órdenes de compra: ``in_full_ratio`` = orders with nothing pending / issued.
    - Tiempo de entrega: ``on_time_ratio`` = on time / admitted (the supplier has delivery
      days in the C.O.; on time is the first delivery by the deadline).
    - OTIF: ``otif_ratio`` = on time × in full; ``otif`` counts the orders both.
    - Valor: ``value_ratio`` = received / asked.
    - Líneas: ``lines_ratio`` = lines with nothing pending / asked.
    """

    orders: int
    admitted: int
    on_time: int
    late: int
    in_full: int
    otif: int
    lines: int
    lines_pending: int
    lines_received: int
    lines_on_time: int
    lines_late: int
    qty: Decimal
    qty_pending: Decimal
    qty_received: Decimal
    value: Decimal
    value_pending: Decimal
    value_received: Decimal
    # Distinct references and suppliers.
    items: int
    suppliers: int
    qty_ratio: Decimal | None
    in_full_ratio: Decimal | None
    on_time_ratio: Decimal | None
    otif_ratio: Decimal | None
    value_ratio: Decimal | None
    lines_ratio: Decimal | None


class DashboardGroupResponse(BaseModel):
    """A row of a dashboard table: the key, its name, the second key of a pair and the same
    sums as the cards."""

    key: str | None
    name: str | None
    detail_key: str | None
    detail_name: str | None
    # The commercial supplier label on supplier and reference rows.
    label: str | None
    supplier_class: str | None
    item_class: str | None
    # Who answers for the reason, on reason rows.
    responsible: str | None
    totals: OtifResponse


class DashboardResponse(BaseModel):
    since: date
    until: date
    kpis: OtifResponse
    # The horizontal bars of the OTIF by C.O. (and the C.O. detail).
    by_co: list[DashboardGroupResponse]
    as_of: datetime | None


class BreakdownResponse(BaseModel):
    dimension: str
    # The filters a click on a row sets: key → ``filters[0]``, detail key → ``filters[1]``.
    filters: list[str | None]
    items: list[DashboardGroupResponse]
    total: int
    page: int
    size: int


class OptionsResponse(BaseModel):
    cos: list[Choice]
    suppliers: list[Choice]
    responsibles: list[str]


# --- Mapping ---


def _kpis(totals: Totals) -> KpisResponse:
    return KpisResponse(
        lines=totals.lines,
        on_time=totals.on_time,
        late=totals.late,
        no_entry=totals.no_entry,
        no_lead_time=totals.no_lead_time,
        lines_ratio=totals.lines_ratio,
        lines_pending=totals.lines_pending,
        late_without_reason=totals.late_without_reason,
        pending_without_reason=totals.pending_without_reason,
        value=totals.value,
        value_pending=totals.value_pending,
        value_received=totals.value - totals.value_pending,
        value_ratio=totals.value_ratio,
        dates_automatic=totals.dates_automatic,
        dates_manual=totals.dates_manual,
        dates_to_review=totals.dates_to_review,
    )


def _reason(item: Reason) -> ReasonResponse:
    return ReasonResponse(
        id=item.id,
        kind=item.kind,
        code=item.code,
        name=item.name,
        responsible=item.responsible,
        is_active=item.is_active,
        sort_order=item.sort_order,
    )


def _brief(item: Reason | None) -> ReasonBrief | None:
    if item is None:
        return None
    return ReasonBrief(id=item.id, name=item.name, responsible=item.responsible)


def _line(row: LineRow) -> LineResponse:
    line = row.line
    return LineResponse(
        line_key=line.line_key,
        co=line.co,
        document=line.document,
        order_date=line.order_date,
        effective_date=row.effective_date,
        date_source=row.date_source,
        original_document=row.original_document,
        reference=line.reference,
        fulfilled_at=line.fulfilled_at,
        fulfilled_on=line.fulfilled_on,
        expected_on=line.expected_on,
        first_entry_on=line.first_entry_on,
        last_entry_on=line.last_entry_on,
        entry_documents=line.entry_documents,
        deadline=row.deadline,
        lead_days=row.lead_days,
        delivery_type=row.delivery_type,
        status=row.status,
        days_late=row.days_late,
        warehouse=line.warehouse,
        sku=line.sku,
        description=line.description,
        supplier_label=line.supplier_label,
        supplier_nit=line.supplier_nit,
        supplier_name=line.supplier_name,
        qty_ordered=line.qty_ordered,
        qty_received=line.qty_received,
        qty_pending=line.qty_pending,
        unit_price=line.unit_price,
        value_ordered=line.value_ordered,
        value_pending=line.value_pending,
        is_pending=line.is_pending,
        delay_reason=_brief(row.delay_reason),
        delay_by=row.delay_by,
        delay_at=row.delay_at,
        shortage_reason=_brief(row.shortage_reason),
        shortage_by=row.shortage_by,
        shortage_at=row.shortage_at,
        note=row.note,
        note_by=row.note_by,
        note_at=row.note_at,
    )


def _order(item: OrderGroup) -> OrderResponse:
    return OrderResponse(
        co=item.co,
        document=item.document,
        supplier_nit=item.supplier_nit,
        supplier_label=item.supplier_label,
        supplier_name=item.supplier_name,
        order_date=item.order_date,
        effective_date=item.effective_date,
        lines=item.lines,
        late_lines=item.late_lines,
        late_without_reason=item.late_without_reason,
        value=item.value,
        late_value=item.late_value,
        first_entry_on=item.first_entry_on,
        last_entry_on=item.last_entry_on,
        reason=_brief(item.reason),
        mixed_reasons=item.mixed_reasons,
    )


def _lead_time(item: LeadTime) -> LeadTimeResponse:
    return LeadTimeResponse(
        co=item.co,
        nit=item.nit,
        supplier_name=item.supplier_name,
        days=item.days,
        delivery_type=item.delivery_type,
        updated_by=item.updated_by,
        updated_at=item.updated_at,
    )


def _reason_filter(value: str | None) -> tuple[UUID | None, bool]:
    if not value:
        return None, False
    if value == WITHOUT_REASON:
        return None, True
    try:
        return UUID(value), False
    except ValueError as exc:
        raise InvalidInputError("Motivo inválido") from exc


class FilterParams:
    """The filters of the lines, from the query string."""

    def __init__(
        self,
        since: date | None = _SINCE,
        until: date | None = _UNTIL,
        co: str | None = _CO,
        supplier: str | None = _SUPPLIER,
        document: str | None = _DOCUMENT,
        q: str | None = _SEARCH,
        status: Status | None = _STATUS,
        delay_reason: str | None = _DELAY_REASON,
        shortage_reason: str | None = _SHORTAGE_REASON,
        pending: bool | None = _PENDING,
        dates_to_review: bool = _REVIEW,
        sku: str | None = _SKU,
        supplier_class: ClassFilter | None = _SUPPLIER_CLASS,
        item_class: ClassFilter | None = _ITEM_CLASS,
        delay_responsible: str | None = _DELAY_RESPONSIBLE,
        shortage_responsible: str | None = _SHORTAGE_RESPONSIBLE,
    ) -> None:
        self.since = since
        self.until = until
        self.co = co
        self.supplier = supplier
        self.document = document
        self.q = q
        self.status = status
        self.delay_reason = delay_reason
        self.shortage_reason = shortage_reason
        self.pending = pending
        self.dates_to_review = dates_to_review
        self.sku = sku
        self.supplier_class = supplier_class
        self.item_class = item_class
        self.delay_responsible = delay_responsible
        self.shortage_responsible = shortage_responsible

    def build(self, service: SupplierServiceLevelService) -> LineFilters:
        since, until = service.period(self.since, self.until)
        delay_id, delay_without = _reason_filter(self.delay_reason)
        shortage_id, shortage_without = _reason_filter(self.shortage_reason)
        document = (self.document or "").strip()
        return LineFilters(
            since=since,
            until=until,
            co=(self.co or "").strip() or None,
            supplier=(self.supplier or "").strip() or None,
            document=(order_document(document) or document) if document else None,
            q=self.q or None,
            status=self.status,
            delay_reason_id=delay_id,
            delay_without_reason=delay_without,
            shortage_reason_id=shortage_id,
            shortage_without_reason=shortage_without,
            pending=self.pending,
            dates_to_review=self.dates_to_review,
            sku=(self.sku or "").strip() or None,
            supplier_class=self.supplier_class,
            item_class=self.item_class,
            delay_responsible=(self.delay_responsible or "").strip().upper() or None,
            shortage_responsible=(self.shortage_responsible or "").strip().upper() or None,
        )


_filters = Depends(FilterParams)


def _otif(totals: OtifTotals) -> OtifResponse:
    return OtifResponse(
        orders=totals.orders,
        admitted=totals.admitted,
        on_time=totals.on_time,
        late=totals.late,
        in_full=totals.in_full,
        otif=totals.otif,
        lines=totals.lines,
        lines_pending=totals.lines_pending,
        lines_received=totals.lines_received,
        lines_on_time=totals.lines_on_time,
        lines_late=totals.lines_late,
        qty=totals.qty,
        qty_pending=totals.qty_pending,
        qty_received=totals.qty_received,
        value=totals.value,
        value_pending=totals.value_pending,
        value_received=totals.value_received,
        items=totals.items,
        suppliers=totals.suppliers,
        qty_ratio=totals.qty_ratio,
        in_full_ratio=totals.in_full_ratio,
        on_time_ratio=totals.on_time_ratio,
        otif_ratio=totals.otif_ratio,
        value_ratio=totals.value_ratio,
        lines_ratio=totals.lines_ratio,
    )


def _dashboard_group(item: DashboardGroup) -> DashboardGroupResponse:
    return DashboardGroupResponse(
        key=item.key,
        name=item.name,
        detail_key=item.detail_key,
        detail_name=item.detail_name,
        label=item.label,
        supplier_class=item.supplier_class,
        item_class=item.item_class,
        responsible=item.responsible,
        totals=_otif(item.totals),
    )


# --- Endpoints ---


@router.get("/permissions", response_model=PermissionsResponse)
@inject
async def permissions(
    principal: Principal = _principal, service: SupplierServiceLevelService = _service
) -> PermissionsResponse:
    """What the caller may do in each view (open: a caller with nothing gets ``false``)."""

    access = await service.permissions(principal)
    return PermissionsResponse(
        modules={
            key: ModuleAccessResponse(can_read=item.can_read, can_manage=item.can_manage)
            for key, item in access.items()
        },
        can_manage=access[SUPPLIER_SERVICE_LEVEL].can_manage,
        can_manage_novelties=access[SUPPLIER_SERVICE_LEVEL].can_manage
        or access[DELIVERY_NOVELTIES].can_manage,
    )


@router.get("/dashboard", response_model=DashboardResponse, dependencies=[_ANY_GATE])
@inject
async def dashboard(
    filters: FilterParams = _filters, service: SupplierServiceLevelService = _service
) -> DashboardResponse:
    """The cards of the period (the current month by default): quantities, purchase orders,
    delivery time, OTIF, value and lines, and the same by C.O. Every filter narrows them."""

    board = await service.dashboard(filters.build(service))
    return DashboardResponse(
        since=board.since,
        until=board.until,
        kpis=_otif(board.totals),
        by_co=[_dashboard_group(item) for item in board.by_co],
        as_of=board.as_of,
    )


@router.get("/dashboard/breakdown", response_model=BreakdownResponse, dependencies=[_ANY_GATE])
@inject
async def breakdown(
    dimension: Dimension = _DIMENSION,
    filters: FilterParams = _filters,
    sort: GroupSort = _GROUP_SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: SupplierServiceLevelService = _service,
) -> BreakdownResponse:
    """A table of the dashboard: the lines grouped by C.O., supplier, reference, supplier ×
    reference, C.O. × supplier, supplier class, reference class, supplier × reference class,
    delay reason (late lines) or shortage reason (lines with something pending). ``filters``
    says which filters a click on a row sets."""

    result = await service.breakdown(
        filters.build(service), dimension, sort, order == "desc", page, size
    )
    return BreakdownResponse(
        dimension=result.dimension,
        filters=list(DIMENSION_FILTERS[result.dimension]),
        items=[_dashboard_group(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.get("/reasons", response_model=list[ReasonResponse], dependencies=[_ANY_GATE])
@inject
async def list_reasons(
    kind: ReasonKind | None = _KIND,
    include_inactive: bool = _INACTIVE,
    service: SupplierServiceLevelService = _service,
) -> list[ReasonResponse]:
    """The reasons of one catalog (or both), in their order; the active ones unless asked."""

    return [_reason(item) for item in await service.reasons(kind, include_inactive)]


@router.get("/reasons/responsibles", response_model=list[str], dependencies=[_ANY_GATE])
@inject
async def list_responsibles(service: SupplierServiceLevelService = _service) -> list[str]:
    """Who answers for the active reasons (PROVEEDOR, JDH, COMPRAS, EXTERNO …)."""

    return await service.responsibles()


@router.post(
    "/reasons",
    response_model=ReasonResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_LEVEL_GATE],
)
@inject
async def create_reason(
    body: ReasonCreate,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> ReasonResponse:
    """Add a reason to a catalog (``nivel-servicio-proveedores: manage``)."""

    return _reason(await service.create_reason(principal, body.kind, body.name, body.responsible))


@router.patch("/reasons/{reason_id}", response_model=ReasonResponse, dependencies=[_LEVEL_GATE])
@inject
async def update_reason(
    reason_id: UUID,
    body: ReasonPatch,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> ReasonResponse:
    """Rename a reason, change its responsible or switch it off; the lines keep it."""

    return _reason(
        await service.update_reason(
            principal,
            reason_id,
            name=body.name,
            responsible=body.responsible,
            is_active=body.is_active,
        )
    )


@router.get("/options", response_model=OptionsResponse, dependencies=[_ANY_GATE])
@inject
async def options(
    filters: FilterParams = _filters, service: SupplierServiceLevelService = _service
) -> OptionsResponse:
    """The C.O. and suppliers (by NIT) of the period's lines, for the dropdowns."""

    period = filters.build(service)
    choices = await service.choices(period.since, period.until)
    return OptionsResponse(
        cos=[Choice(code=code, name=name) for code, name in choices.cos.items()],
        suppliers=[Choice(code=code, name=name) for code, name in choices.suppliers.items()],
        responsibles=await service.responsibles(),
    )


@router.get("/lines", response_model=LinesPageResponse, dependencies=[_EITHER_GATE])
@inject
async def list_lines(
    filters: FilterParams = _filters,
    sort: LineSort = _LINE_SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: SupplierServiceLevelService = _service,
) -> LinesPageResponse:
    """The lines of the purchase orders fulfilled in the period (the current month by default)
    with the KPIs of the whole filter. ``shortage_reason=none`` keeps the short lines without
    reason («faltantes sin motivo»)."""

    result = await service.lines(filters.build(service), sort, order == "desc", page, size)
    return LinesPageResponse(
        items=[_line(row) for row in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        since=result.since,
        until=result.until,
        kpis=_kpis(result.totals),
        as_of=result.as_of,
    )


@router.put("/lines/reason", response_model=AssignedResponse, dependencies=[_EITHER_GATE])
@inject
async def assign_reasons(
    body: LineReasonAssignment,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> AssignedResponse:
    """Give lines a reason of ``incumplimiento`` (late lines) or ``faltante`` (lines with
    quantity pending); ``null`` takes it away."""

    rows = await service.set_reason(principal, body.kind, body.line_keys, body.reason_id)
    return AssignedResponse(updated=len(rows), items=[_line(row) for row in rows])


@router.put("/lines/{line_key}/note", response_model=LineResponse, dependencies=[_LEVEL_GATE])
@inject
async def set_note(
    line_key: str,
    body: NoteBody,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> LineResponse:
    """The line's observation (empty takes it away)."""

    if len(line_key) > 64:
        raise InvalidInputError("Línea inválida")
    return _line(await service.set_note(principal, line_key, body.note))


@router.put("/orders/original", response_model=OriginalOrderResponse, dependencies=[_LEVEL_GATE])
@inject
async def correct_original(
    body: OriginalOrderBody,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> OriginalOrderResponse:
    """Type the original order of an order by hand («Corregir manualmente»): an order of the
    same supplier, not newer. Its date counts for every line of the order; ``null`` goes back
    to the automatic one."""

    result = await service.correct_order(
        principal, body.co, body.document, body.original, body.original_co
    )
    correction = result.correction
    return OriginalOrderResponse(
        co=result.co,
        document=result.document,
        correction=None
        if correction is None
        else CorrectionResponse(
            original_co=correction.original_co,
            original_document=correction.original_document,
            original_date=correction.original_date,
            corrected_by=correction.corrected_by,
            corrected_at=correction.corrected_at,
        ),
        items=[_line(row) for row in result.lines],
    )


@router.get("/orders", response_model=OrdersPageResponse, dependencies=[_EITHER_GATE])
@inject
async def list_orders(
    since: date | None = _SINCE,
    until: date | None = _UNTIL,
    co: str | None = _CO,
    supplier: str | None = _SUPPLIER,
    document: str | None = _DOCUMENT_PART,
    without_reason: bool = _WITHOUT_REASON,
    sort: OrderSort = _ORDER_SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: SupplierServiceLevelService = _service,
) -> OrdersPageResponse:
    """Novedades por incumplimiento en tiempo de entrega: the orders fulfilled in the period
    with late lines, by C.O. + supplier + order. ``without_reason=true`` keeps the ones with a
    late line without reason. «Ver líneas» is ``GET /lines?co=…&document=…``."""

    period_since, period_until = service.period(since, until)
    result = await service.orders(
        OrderFilters(
            since=period_since,
            until=period_until,
            co=(co or "").strip() or None,
            supplier=(supplier or "").strip() or None,
            document=(document or "").strip() or None,
            without_reason=without_reason,
        ),
        sort,
        order == "desc",
        page,
        size,
    )
    return OrdersPageResponse(
        items=[_order(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        since=result.since,
        until=result.until,
        kpis=_kpis(result.totals),
        as_of=result.as_of,
    )


@router.put("/orders/reason", response_model=OrderAssignedResponse, dependencies=[_EITHER_GATE])
@inject
async def assign_orders(
    body: OrderReasonAssignment,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> OrderAssignedResponse:
    """Give every late line of the orders the same reason of ``incumplimiento`` («Aplicar a
    todas»); ``null`` takes it away."""

    updated = await service.assign_orders(
        principal, [(item.co, item.document) for item in body.orders], body.reason_id
    )
    return OrderAssignedResponse(updated=updated)


@router.get("/lead-times", response_model=LeadTimePageResponse, dependencies=[_EITHER_GATE])
@inject
async def list_lead_times(
    co: str | None = _LT_CO,
    q: str | None = _LT_SEARCH,
    page: int = _PAGE,
    size: int = _SIZE,
    service: SupplierServiceLevelService = _service,
) -> LeadTimePageResponse:
    """The suppliers' delivery days by C.O. and NIT."""

    result = await service.lead_times(co, q, page, size)
    return LeadTimePageResponse(
        items=[_lead_time(item) for item in result.items],
        total=result.total,
        page=page,
        size=size,
    )


@router.put("/lead-times", response_model=LeadTimeResponse, dependencies=[_LEVEL_GATE])
@inject
async def save_lead_time(
    body: LeadTimeBody,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> LeadTimeResponse:
    """Add or change the delivery days of a supplier in a C.O."""

    return _lead_time(
        await service.save_lead_time(
            principal, body.co, body.nit, body.supplier_name, body.days, body.delivery_type
        )
    )


@router.delete(
    "/lead-times/{co}/{nit}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_LEVEL_GATE],
)
@inject
async def delete_lead_time(
    co: str,
    nit: str,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> None:
    """Forget the delivery days of a supplier in a C.O."""

    await service.delete_lead_time(principal, co, nit)


@router.post(
    "/lead-times/upload",
    response_model=LeadTimeUploadResponse,
    dependencies=[_LEVEL_GATE],
)
@inject
async def upload_lead_times(
    file: UploadFile = File(...),  # noqa: B008
    replace: bool = _REPLACE,
    principal: Principal = _principal,
    service: SupplierServiceLevelService = _service,
) -> LeadTimeUploadResponse:
    """Take the area's «Tiempos de entrega Proveedor» workbook (C.O., Proveedor, NIT, Tiempo
    entrega (días), Tipo entrega). Each C.O. + NIT is added or changed; ``replace=true``
    drops the ones the workbook does not have."""

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise InvalidInputError("El archivo pasa de 10 MB")
    items, problems = read_lead_time_workbook(content)
    result = await service.upload_lead_times(principal, items, problems, replace)
    return LeadTimeUploadResponse(
        saved=result.saved, replaced=result.replaced, problems=result.problems
    )


__all__ = ["router"]
