"""Endpoints of Ventas y márgenes (Ventas e inventarios): the sale, cost and gross margin by day,
month or year and by operation center, warehouse, product group, channel or reference, read from
the daily copy. Read-only: whoever reads the module sees it all. The filters' values come from
``GET /inventory/options`` and the supplier search from ``GET /commercial/suppliers``."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import quote

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.sales.application.service import MAX_PAGE_SIZE, SalesService
from app.modules.sales.domain.entities import GroupRow, SalesFilters, Totals
from app.modules.sales.domain.modules import SALES_MARGINS

router = APIRouter(dependencies=[Depends(require_permission(SALES_MARGINS))])
_service = Depends(Provide[ApplicationContainer.v1_container.sales_service])

Segment = Literal["bp", "bsp", "promocional", "otras"]
Grain = Literal["dia", "mes", "anio"]
Dimension = Literal[
    "co",
    "bodega",
    "categoria",
    "subcategoria",
    "linea",
    "fabricante",
    "proveedor",
    "canal",
    "referencia",
]
GroupSort = Literal["sales", "cost", "margin", "margin_pct", "qty", "key"]
Order = Literal["asc", "desc"]
Discounts = Literal["excluir", "incluir"]
EXPORT_ROWS = 20000

_SINCE = Query(default=None, description="First day (January 1 of this year)")
_UNTIL = Query(default=None, description="Last day (today)")
_YEAR = Query(
    default=None, ge=2000, description="A whole year (this one by default); wins over since/until"
)
_MONTH = Query(default=None, ge=1, le=12, description="One month of the year (this year's alone)")
_CO = Query(default=None, max_length=10, description="Operation center of the warehouse (001)")
_SEGMENTS = Query(default=None, description="Whole warehouse segments; none: every warehouse")
_WAREHOUSES = Query(default=None, description="Single warehouses besides the segments")
_GROUP = Query(default=None, max_length=120)
_MANUFACTURER = Query(default=None, max_length=160)
_SUPPLIER = Query(default=None, max_length=20, description="Commercial supplier code")
_CHANNEL = Query(default=None, max_length=120, description="The customer's channel")
_REFERENCE = Query(default=None, max_length=40, description="One reference (SKU), exactly")
_DISCOUNTS = Query(
    default=None, description="excluir (default, the net sale) or incluir the NC530535 lines"
)
_GRAIN = Query(
    default=None, description="dia, mes or anio; by default by day for one month, else by month"
)
_BY = Query(default="co")
_SORT = Query(default="sales")
_ORDER = Query(default="desc")
_PAGE = Query(default=1, ge=1)
_SIZE = Query(default=50, ge=1, le=MAX_PAGE_SIZE)


class FilterParams:
    """The filters every view of the module shares."""

    def __init__(
        self,
        since: date | None = _SINCE,
        until: date | None = _UNTIL,
        co: str | None = _CO,
        segments: list[Segment] | None = _SEGMENTS,
        warehouses: list[str] | None = _WAREHOUSES,
        category: str | None = _GROUP,
        subcategory: str | None = _GROUP,
        line: str | None = _GROUP,
        manufacturer: str | None = _MANUFACTURER,
        supplier: str | None = _SUPPLIER,
        channel: str | None = _CHANNEL,
        reference: str | None = _REFERENCE,
        discounts: Discounts | None = _DISCOUNTS,
        year: int | None = _YEAR,
        month: int | None = _MONTH,
    ) -> None:
        self.month = month
        self.values = {
            "year": year,
            "month": month,
            "since": since,
            "until": until,
            "co": co,
            "segments": segments,
            "warehouses": warehouses,
            "category": category,
            "subcategory": subcategory,
            "line": line,
            "manufacturer": manufacturer,
            "supplier": supplier,
            "channel": channel,
            "reference": reference,
            "discounts": discounts,
        }

    def to_filters(self, service: SalesService) -> SalesFilters:
        return service.filters(**self.values)


_filters = Depends(FilterParams)


# --- Schemas ---


class AppliedFilters(BaseModel):
    since: date
    until: date
    co: str | None
    segments: list[str]
    warehouses: list[str]
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None
    supplier: str | None
    channel: str | None
    reference: str | None
    discounts: str


class TotalsResponse(BaseModel):
    """Sale, cost of sales and gross margin, before VAT."""

    sales: Decimal
    cost: Decimal
    margin: Decimal = Field(description="Sale − cost")
    margin_pct: Decimal | None = Field(description="Margin over the sale, 0 to 1")
    qty: Decimal
    lines: int


class PeriodResponse(TotalsResponse):
    period: str = Field(description="2026-04-03, 2026-04 or 2026")


class SummaryResponse(BaseModel):
    filters: AppliedFilters
    grain: str
    totals: TotalsResponse
    periods: list[PeriodResponse]
    copied_until: date | None = Field(description="The day of the last copy")
    missing_months: list[date] = Field(description="Months of the range not copied yet")


class GroupResponse(TotalsResponse):
    key: str | None
    name: str | None
    co: str | None = Field(description="A warehouse's operation center")
    segment: str | None = Field(description="A warehouse's segment")
    share: Decimal | None = Field(description="Part of the sale of the filters, 0 to 1")


class BreakdownResponse(BaseModel):
    filters: AppliedFilters
    by: str
    rows: list[GroupResponse]
    count: int = Field(description="Rows of the breakdown")
    total: TotalsResponse
    page: int
    size: int


class MonthLoadResponse(BaseModel):
    month: date
    rows: int
    sales: Decimal = Field(description="Sale without the commercial discounts")
    cost: Decimal
    loaded_at: datetime


class StatusResponse(BaseModel):
    months: list[MonthLoadResponse]
    missing: list[date]


def _applied(filters: SalesFilters) -> AppliedFilters:
    return AppliedFilters(
        since=filters.since,
        until=filters.until,
        co=filters.co,
        segments=list(filters.segments),
        warehouses=list(filters.warehouses),
        category=filters.category,
        subcategory=filters.subcategory,
        line=filters.line,
        manufacturer=filters.manufacturer,
        supplier=filters.supplier,
        channel=filters.channel,
        reference=filters.reference,
        discounts="incluir" if filters.include_discounts else "excluir",
    )


def _totals(totals: Totals) -> dict:
    return {
        "sales": totals.sales,
        "cost": totals.cost,
        "margin": totals.margin,
        "margin_pct": totals.margin_pct,
        "qty": totals.qty,
        "lines": totals.lines,
    }


def _group(row: GroupRow) -> GroupResponse:
    return GroupResponse(
        key=row.key,
        name=row.name,
        co=row.co,
        segment=row.segment,
        share=row.share,
        **_totals(row.totals),
    )


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("0.0001")), "f").replace(".", ",")
    return str(value)


# --- Endpoints ---


@router.get("/summary", response_model=SummaryResponse, summary="Sales and gross margin")
@inject
async def summary(
    params: FilterParams = _filters,
    grain: Grain | None = _GRAIN,
    service: SalesService = _service,
) -> SummaryResponse:
    """The cards (sale, cost, gross margin) and the series by day, month or year. Without
    ``grain`` the series goes by day when one month is chosen and by month otherwise."""

    chosen = grain or ("dia" if params.month is not None else "mes")
    result = await service.summary(params.to_filters(service), chosen)
    return SummaryResponse(
        filters=_applied(result.filters),
        grain=result.grain,
        totals=TotalsResponse(**_totals(result.totals)),
        periods=[
            PeriodResponse(period=row.period, **_totals(row.totals)) for row in result.periods
        ],
        copied_until=result.copied_until,
        missing_months=result.missing_months,
    )


@router.get("/breakdown", response_model=BreakdownResponse, summary="Sales by a dimension")
@inject
async def breakdown(
    params: FilterParams = _filters,
    by: Dimension = _BY,
    sort: GroupSort = _SORT,
    order: Order = _ORDER,
    page: int = _PAGE,
    size: int = _SIZE,
    service: SalesService = _service,
) -> BreakdownResponse:
    """A page of the sale, cost and gross margin by operation center (default), warehouse,
    category, subcategory, line, manufacturer, supplier, channel or reference."""

    result = await service.breakdown(
        params.to_filters(service), by, sort=sort, order=order, page=page, size=size
    )
    return BreakdownResponse(
        filters=_applied(result.filters),
        by=result.by,
        rows=[_group(row) for row in result.rows],
        count=result.count,
        total=TotalsResponse(**_totals(result.total)),
        page=page,
        size=size,
    )


@router.get(
    "/breakdown/export",
    summary="Sales by a dimension as CSV",
    responses={200: {"content": {"text/csv": {}}}},
)
@inject
async def breakdown_export(
    params: FilterParams = _filters,
    by: Dimension = _BY,
    sort: GroupSort = _SORT,
    order: Order = _ORDER,
    service: SalesService = _service,
) -> Response:
    """Every row of the breakdown (up to 20 000) and the total (`;`, UTF-8 with BOM)."""

    filters = params.to_filters(service)
    rows: list[GroupRow] = []
    total = Totals()
    count = 1
    page = 1
    while len(rows) < min(count, EXPORT_ROWS):
        result = await service.breakdown(
            filters, by, sort=sort, order=order, page=page, size=MAX_PAGE_SIZE
        )
        rows.extend(result.rows)
        count = result.count
        total = result.total
        if not result.rows:
            break
        page += 1
    buffer = io.StringIO()
    buffer.write("﻿")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        ["Clave", "Nombre", "Venta", "Venta a costo", "Margen bruto", "% margen", "Cantidad"]
    )
    for row in [*rows[:EXPORT_ROWS], GroupRow(None, "Total", total)]:
        writer.writerow(
            [
                _cell(row.key),
                _cell(row.name),
                _cell(row.totals.sales),
                _cell(row.totals.cost),
                _cell(row.totals.margin),
                _cell(row.totals.margin_pct),
                _cell(row.totals.qty),
            ]
        )
    filename = f"ventas-{by}-{filters.since.isoformat()}-a-{filters.until.isoformat()}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/status", response_model=StatusResponse, summary="Months copied")
@inject
async def status(service: SalesService = _service) -> StatusResponse:
    """The months of the copy and the ones still missing."""

    report = await service.status()
    return StatusResponse(
        months=[
            MonthLoadResponse.model_validate(load, from_attributes=True) for load in report.months
        ],
        missing=report.missing,
    )


__all__ = ["router"]
