"""Endpoints of Inventarios (Ventas e inventarios): the stock against the cost of its sales by
operation center, warehouse or product group, and its references. Read-only: whoever reads the
module sees it all."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.inventory.application.service import (
    MAX_PAGE_SIZE,
    MAX_WAREHOUSES,
    InventoryService,
)
from app.modules.inventory.domain.entities import (
    BY_WAREHOUSE,
    SEGMENT_LABELS,
    SEGMENTS,
    GroupRow,
    InventoryFilters,
    ItemRow,
    Window,
)
from app.modules.inventory.domain.modules import INVENTORY
from app.modules.purchases.domain.modules import PENDING_ORDERS, PURCHASES_RECEIVED
from app.modules.sales.domain.modules import SALES_MARGINS

router = APIRouter()
_GATE = Depends(require_permission(INVENTORY))
# The options also feed the filters of the purchases views of the same section.
_OPTIONS_GATE = Depends(
    require_permission(INVENTORY, PENDING_ORDERS, PURCHASES_RECEIVED, SALES_MARGINS)
)
_service = Depends(Provide[ApplicationContainer.v1_container.inventory_service])

Segment = Literal["bp", "bsp", "promocional", "otras"]
Basis = Literal["calendario", "habiles"]
Status = Literal["agotada", "sobreinventario", "sin_venta", "normal"]
ItemSort = Literal["value", "cost", "days", "sku", "description", "co", "qty", "warehouse"]
Order = Literal["asc", "desc"]
Dimension = Literal["co", "bodega", "categoria", "subcategoria", "linea", "fabricante", "proveedor"]
ItemGrain = Literal["co", "bodega"]

_CO = Query(default=None, max_length=10, description="Operation center (001)")
_GROUP = Query(default=None, max_length=120)
_MANUFACTURER = Query(default=None, max_length=160)
_SUPPLIER = Query(default=None, max_length=20, description="Commercial supplier code")
_CHANNEL = Query(
    default=None, max_length=120, description="Customer channel; narrows the sales only"
)
_SEGMENTS = Query(
    default=None,
    description="Whole warehouse segments counted. With neither segments nor warehouses: all "
    "but promocional",
)
_WAREHOUSES = Query(
    default=None,
    description=f"Single warehouses counted besides the segments (codes, up to {MAX_WAREHOUSES})",
)
_WINDOW = Query(default=None, ge=1, description="Sales days, 90 by default")
_OVERSTOCK = Query(
    default=None, ge=1, description="Days of inventory from which there is overstock"
)
_BASIS = Query(default=None, description="calendario (default) or habiles")
_BY = Query(default="co", description="The breakdown of the table")
_GRAIN = Query(default="co", description="co: a row per center; bodega: a row per warehouse")
_STATUS = Query(default=None)
_SEARCH = Query(default=None, max_length=100, description="Reference or description")
_SORT = Query(default="value")
_ORDER = Query(default="desc")
_PAGE = Query(default=1, ge=1)
_SIZE = Query(default=50, ge=1, le=MAX_PAGE_SIZE)


class FilterParams:
    """The filters every view of the module shares."""

    def __init__(
        self,
        co: str | None = _CO,
        category: str | None = _GROUP,
        subcategory: str | None = _GROUP,
        line: str | None = _GROUP,
        manufacturer: str | None = _MANUFACTURER,
        supplier: str | None = _SUPPLIER,
        channel: str | None = _CHANNEL,
        segments: list[Segment] | None = _SEGMENTS,
        warehouses: list[str] | None = _WAREHOUSES,
        window_days: int | None = _WINDOW,
        overstock_days: int | None = _OVERSTOCK,
        basis: Basis | None = _BASIS,
    ) -> None:
        self.co = co
        self.category = category
        self.subcategory = subcategory
        self.line = line
        self.manufacturer = manufacturer
        self.supplier = supplier
        self.channel = channel
        self.segments = segments
        self.warehouses = warehouses
        self.window_days = window_days
        self.overstock_days = overstock_days
        self.basis = basis

    def to_filters(self, service: InventoryService) -> InventoryFilters:
        return service.filters(
            co=self.co,
            category=self.category,
            subcategory=self.subcategory,
            line=self.line,
            manufacturer=self.manufacturer,
            supplier=self.supplier,
            channel=self.channel,
            segments=self.segments,
            warehouses=self.warehouses,
            window_days=self.window_days,
            overstock_days=self.overstock_days,
            basis=self.basis,
        )


_filters = Depends(FilterParams)


# --- Schemas ---


class WindowResponse(BaseModel):
    """The sales days measured."""

    since: date
    until: date
    calendar_days: int
    working_days: int = Field(description="Monday to Saturday without Colombia's holidays")


class AppliedFilters(BaseModel):
    """The filters as applied, with the defaults filled in."""

    co: str | None
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None
    supplier: str | None
    channel: str | None
    segments: list[str]
    warehouses: list[str]
    window_days: int
    overstock_days: int
    basis: str


class GroupResponse(BaseModel):
    """One row of the breakdown, or the national total (``key`` null)."""

    key: str | None = Field(description="Center, warehouse, category... code; null: no value")
    name: str | None
    co: str | None = Field(description="The operation center of a center's or warehouse's row")
    segment: str | None = Field(description="The warehouse's segment, in the warehouse breakdown")
    stock_by_segment: dict[str, Decimal] = Field(description="Stock at cost of each segment")
    stock: Decimal = Field(description="Stock at cost of the warehouses chosen")
    cost: Decimal = Field(description="Cost of the sales of the window")
    days: Decimal | None = Field(description="Days of inventory in calendar days")
    working_days: Decimal | None = Field(description="Days of inventory in working days")
    references_with_stock: int
    out_of_stock: int = Field(description="References sold in the window without stock")
    overstock: int
    overstock_value: Decimal
    no_sales: int = Field(description="References with stock that did not sell in the window")
    no_sales_value: Decimal


class SegmentResponse(BaseModel):
    """A warehouse segment and its name."""

    code: str
    label: str


class SummaryResponse(BaseModel):
    """A breakdown of the stock against the sales."""

    filters: AppliedFilters
    window: WindowResponse
    by: str
    segments: list[SegmentResponse]
    rows: list[GroupResponse]
    total: GroupResponse
    stock_taken_at: datetime | None = Field(description="When SIESA's stock photo was taken")


class ItemResponse(BaseModel):
    """One reference in one operation center (or warehouse)."""

    co: str
    warehouse: str | None
    sku: str | None
    description: str | None
    supplier_code: str | None
    supplier: str | None
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None
    stock: Decimal
    qty: Decimal
    stock_by_segment: dict[str, Decimal]
    cost: Decimal
    qty_sold: Decimal
    days: Decimal | None = Field(description="Days of inventory in the filters' basis")
    status: str
    last_sale: date | None


class ItemPageResponse(BaseModel):
    """A page of references."""

    filters: AppliedFilters
    window: WindowResponse
    items: list[ItemResponse]
    total: int
    page: int
    size: int


class CenterOption(BaseModel):
    code: str
    name: str


class GroupOption(BaseModel):
    category: str
    subcategory: str | None
    line: str | None


class WarehouseOption(BaseModel):
    code: str
    name: str
    co: str | None
    segment: str
    has_stock: bool = Field(description="It holds stock today")
    active: bool


class OptionsResponse(BaseModel):
    """The values the filters offer. Suppliers come from ``GET /commercial/suppliers``."""

    centers: list[CenterOption]
    groups: list[GroupOption] = Field(description="Category, subcategory and line, to cascade")
    manufacturers: list[str]
    channels: list[str]
    segments: list[SegmentResponse]
    warehouses: list[WarehouseOption] = Field(
        description="Active warehouses (and inactive ones with stock) by center and segment"
    )


def _window(window: Window) -> WindowResponse:
    return WindowResponse(
        since=window.since,
        until=window.until,
        calendar_days=window.calendar_days,
        working_days=window.working_days,
    )


def _applied(filters: InventoryFilters) -> AppliedFilters:
    return AppliedFilters(
        co=filters.co,
        category=filters.category,
        subcategory=filters.subcategory,
        line=filters.line,
        manufacturer=filters.manufacturer,
        supplier=filters.supplier,
        channel=filters.channel,
        segments=list(filters.segments),
        warehouses=list(filters.warehouses),
        window_days=filters.window_days,
        overstock_days=filters.overstock_days,
        basis=filters.basis,
    )


def _group(row: GroupRow) -> GroupResponse:
    return GroupResponse.model_validate(row, from_attributes=True)


def _item(row: ItemRow) -> ItemResponse:
    return ItemResponse.model_validate(row, from_attributes=True)


def _segments() -> list[SegmentResponse]:
    return [SegmentResponse(code=code, label=SEGMENT_LABELS[code]) for code in SEGMENTS]


# --- Endpoints ---


@router.get(
    "/summary",
    response_model=SummaryResponse,
    dependencies=[_GATE],
    summary="Stock against sales",
)
@inject
async def summary(
    params: FilterParams = _filters,
    by: Dimension = _BY,
    service: InventoryService = _service,
) -> SummaryResponse:
    """The stock at cost (by segment and in the warehouses chosen), the cost of the sales of
    the window, the days of inventory and the references out of stock, overstocked and without
    sales; by operation center, warehouse, category, subcategory, line, manufacturer or
    supplier, with the national total."""

    result = await service.summary(params.to_filters(service), by)
    return SummaryResponse(
        filters=_applied(result.filters),
        window=_window(result.window),
        by=result.by,
        segments=_segments(),
        rows=[_group(row) for row in result.rows],
        total=_group(result.total),
        stock_taken_at=result.stock_taken_at,
    )


@router.get(
    "/items",
    response_model=ItemPageResponse,
    dependencies=[_GATE],
    summary="References with their status",
)
@inject
async def items(
    params: FilterParams = _filters,
    grain: ItemGrain = _GRAIN,
    status: Status | None = _STATUS,
    q: str | None = _SEARCH,
    sort: ItemSort = _SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: InventoryService = _service,
) -> ItemPageResponse:
    """One row per reference and operation center (or warehouse) with stock or sales."""

    result = await service.items(
        params.to_filters(service),
        by_warehouse=grain == BY_WAREHOUSE,
        status=status,
        search=q,
        sort=sort,
        order=order,
        page=page,
        size=size,
    )
    return ItemPageResponse(
        filters=_applied(result.filters),
        window=_window(result.window),
        items=[_item(row) for row in result.page.items],
        total=result.page.total,
        page=page,
        size=size,
    )


@router.get(
    "/options",
    response_model=OptionsResponse,
    dependencies=[_OPTIONS_GATE],
    summary="Values of the filters",
)
@inject
async def options(service: InventoryService = _service) -> OptionsResponse:
    """Operation centers, product groups, manufacturers, channels, segments and warehouses."""

    found = await service.options()
    return OptionsResponse(
        centers=[CenterOption(code=code, name=name) for code, name in found.centers],
        groups=[GroupOption.model_validate(group, from_attributes=True) for group in found.groups],
        manufacturers=found.manufacturers,
        channels=found.channels,
        segments=_segments(),
        warehouses=[
            WarehouseOption.model_validate(store, from_attributes=True)
            for store in found.warehouses
        ],
    )


__all__ = ["router"]
