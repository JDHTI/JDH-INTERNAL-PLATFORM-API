"""Endpoints of Inventarios (Ventas e inventarios): the stock of each operation center against
the cost of its sales, and its references. Read-only: whoever reads the module sees it all."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.inventory.application.service import MAX_PAGE_SIZE, InventoryService
from app.modules.inventory.domain.entities import (
    SEGMENT_LABELS,
    SEGMENTS,
    CenterRow,
    InventoryFilters,
    ItemRow,
    Window,
)
from app.modules.inventory.domain.modules import INVENTORY

router = APIRouter(dependencies=[Depends(require_permission(INVENTORY))])
_service = Depends(Provide[ApplicationContainer.v1_container.inventory_service])

Segment = Literal["bp", "bsp", "promocional", "otras"]
Basis = Literal["calendario", "habiles"]
Status = Literal["agotada", "sobreinventario", "sin_venta", "normal"]
ItemSort = Literal["value", "cost", "days", "sku", "description", "co", "qty"]
Order = Literal["asc", "desc"]

_CO = Query(default=None, max_length=10, description="Operation center (001)")
_GROUP = Query(default=None, max_length=120)
_MANUFACTURER = Query(default=None, max_length=160)
_SUPPLIER = Query(default=None, max_length=20, description="Commercial supplier code")
_CHANNEL = Query(
    default=None, max_length=120, description="Customer channel; narrows the sales only"
)
_SEGMENTS = Query(
    default=None, description="Warehouse segments counted (default: all but promocional)"
)
_WINDOW = Query(default=None, ge=1, description="Sales days, 90 by default")
_OVERSTOCK = Query(
    default=None, ge=1, description="Days of inventory from which there is overstock"
)
_BASIS = Query(default=None, description="calendario (default) or habiles")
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
    window_days: int
    overstock_days: int
    basis: str


class CenterResponse(BaseModel):
    """One operation center, or the national total."""

    co: str | None
    name: str | None
    stock_by_segment: dict[str, Decimal] = Field(description="Stock at cost of each segment")
    stock: Decimal = Field(description="Stock at cost of the segments chosen")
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
    """The table by operation center."""

    filters: AppliedFilters
    window: WindowResponse
    segments: list[SegmentResponse]
    rows: list[CenterResponse]
    total: CenterResponse
    stock_taken_at: datetime | None = Field(description="When SIESA's stock photo was taken")


class ItemResponse(BaseModel):
    """One reference in one operation center."""

    co: str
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


class OptionsResponse(BaseModel):
    """The values the filters offer. Suppliers come from ``GET /commercial/suppliers``."""

    centers: list[CenterOption]
    groups: list[GroupOption] = Field(description="Category, subcategory and line, to cascade")
    manufacturers: list[str]
    channels: list[str]
    segments: list[SegmentResponse]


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
        window_days=filters.window_days,
        overstock_days=filters.overstock_days,
        basis=filters.basis,
    )


def _center(row: CenterRow) -> CenterResponse:
    return CenterResponse.model_validate(row, from_attributes=True)


def _item(row: ItemRow) -> ItemResponse:
    return ItemResponse.model_validate(row, from_attributes=True)


def _segments() -> list[SegmentResponse]:
    return [SegmentResponse(code=code, label=SEGMENT_LABELS[code]) for code in SEGMENTS]


# --- Endpoints ---


@router.get("/summary", response_model=SummaryResponse, summary="Stock against sales by center")
@inject
async def summary(
    params: FilterParams = _filters,
    service: InventoryService = _service,
) -> SummaryResponse:
    """Each operation center's stock at cost (by segment and in the segments chosen), the cost of
    its sales in the window, its days of inventory, and its references out of stock, overstocked
    and without sales; with the national total."""

    result = await service.summary(params.to_filters(service))
    return SummaryResponse(
        filters=_applied(result.filters),
        window=_window(result.window),
        segments=_segments(),
        rows=[_center(row) for row in result.rows],
        total=_center(result.total),
        stock_taken_at=result.stock_taken_at,
    )


@router.get("/items", response_model=ItemPageResponse, summary="References of the centers")
@inject
async def items(
    params: FilterParams = _filters,
    status: Status | None = _STATUS,
    q: str | None = _SEARCH,
    sort: ItemSort = _SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: InventoryService = _service,
) -> ItemPageResponse:
    """One row per reference and operation center it has stock or sales in, with its status."""

    result = await service.items(
        params.to_filters(service),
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


@router.get("/options", response_model=OptionsResponse, summary="Values of the filters")
@inject
async def options(service: InventoryService = _service) -> OptionsResponse:
    """Operation centers, product groups, manufacturers and channels."""

    found = await service.options()
    return OptionsResponse(
        centers=[CenterOption(code=code, name=name) for code, name in found.centers],
        groups=[GroupOption.model_validate(group, from_attributes=True) for group in found.groups],
        manufacturers=found.manufacturers,
        channels=found.channels,
        segments=_segments(),
    )


__all__ = ["router"]
