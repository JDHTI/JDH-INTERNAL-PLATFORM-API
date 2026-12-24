"""Endpoint of Resumen 360: one page with the stock, the sales, the purchases and the payables.
Read-only: whoever reads the module sees it all. The filters' values come from
``GET /inventory/options`` and the supplier search from ``GET /commercial/suppliers``."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.summary360.application.service import Summary360Service
from app.modules.summary360.domain.entities import TO_DEFINE, SalesFigures
from app.modules.summary360.domain.modules import SUMMARY_360

router = APIRouter(dependencies=[Depends(require_permission(SUMMARY_360))])
_service = Depends(Provide[ApplicationContainer.v1_container.summary360_service])

_YEAR = Query(default=None, ge=2000, description="A whole year (this one by default)")
_MONTH = Query(default=None, ge=1, le=12, description="One month of the year")
_CO = Query(default=None, max_length=10, description="Operation center (001); none: national")
_GROUP = Query(default=None, max_length=120)
_MANUFACTURER = Query(default=None, max_length=160)
_SUPPLIER = Query(default=None, max_length=20, description="Commercial supplier code")
_CHANNEL = Query(default=None, max_length=120, description="Customer channel; the sales only")


class PeriodResponse(BaseModel):
    since: date
    until: date
    days: int = Field(description="Calendar days of the period")
    year: int
    month: int | None


class StockResponse(BaseModel):
    total: Decimal = Field(description="Stock at cost, before VAT")
    sellable: Decimal = Field(description="Without promotional and damaged-goods warehouses")
    not_sellable: Decimal
    cutoff_date: date = Field(description="The cut read: the month's last, or today's")
    as_of: str = Field(description="hoy: the open month's cut; cierre: a closed month")


class CapitalResponse(BaseModel):
    total: Decimal
    stock: Decimal
    pending_orders: Decimal = Field(description="Pending purchase orders before VAT, today")


class PayablesResponse(BaseModel):
    value: Decimal = Field(description="Owed to suppliers (2205, 2210), with VAT")
    cutoff: date
    payment_days: Decimal | None = Field(
        description="Payables ÷ (purchases with VAT of the period ÷ its days)"
    )
    scope: str = Field(description="Always nacional: no filter applies")


class NetCapitalResponse(BaseModel):
    value: Decimal = Field(description="Sellable stock minus payables")
    sellable: Decimal
    payables: Decimal
    payables_cutoff: date
    note: str


class SalesResponse(BaseModel):
    sales: Decimal = Field(description="Net sale before VAT")
    cost: Decimal
    gross_margin: Decimal
    gross_margin_pct: Decimal | None = Field(description="0 to 1")


class PendingOrdersResponse(BaseModel):
    value: Decimal = Field(description="Before VAT")
    lines: int
    older_than_30_value: Decimal
    read_at: datetime


class PurchasesResponse(BaseModel):
    net: Decimal = Field(description="National plus imported goods, net of returns, before VAT")
    imports: Decimal = Field(description="The imported goods, inside net")


class MarginColumn(BaseModel):
    """A column of the margins table. The fields after the gross margin wait for a rule."""

    label: str
    since: date
    until: date
    sales: Decimal
    cost: Decimal
    gross_margin: Decimal
    gross_margin_pct: Decimal | None
    tactical_supports: Decimal | None = None
    supplier_notes: Decimal | None = None
    recomposed_margin: Decimal | None = None
    logistics_expense: Decimal | None = None
    margin_after_logistics: Decimal | None = None


class MarginsResponse(BaseModel):
    month: MarginColumn = Field(description="The period's last month (the current one, if open)")
    period: MarginColumn


class MonthResponse(BaseModel):
    month: str = Field(description="YYYY-MM")
    closing_stock: Decimal | None = Field(description="Stock at the month's last cut")
    cost_of_sales: Decimal


class ToDefineResponse(BaseModel):
    key: str
    label: str
    reason: str


class AppliedFilters(BaseModel):
    co: str | None
    category: str | None
    subcategory: str | None
    line: str | None
    manufacturer: str | None
    supplier: str | None
    channel: str | None
    national: bool = Field(description="No C.O., product or channel filter")


class Summary360Response(BaseModel):
    period: PeriodResponse
    filters: AppliedFilters
    stock: StockResponse | None
    inventory_days: Decimal | None = Field(
        description="Sellable stock ÷ (cost of sales of the period ÷ its days)"
    )
    committed_capital: CapitalResponse
    payables: PayablesResponse | None = Field(description="Null while the DWH computes them")
    net_capital: NetCapitalResponse | None = Field(
        description="Nationally only; null with any C.O., product or channel filter"
    )
    sales: SalesResponse
    pending_orders: PendingOrdersResponse
    purchases: PurchasesResponse
    margins: MarginsResponse
    monthly: list[MonthResponse]
    to_define: list[ToDefineResponse]
    warnings: list[str]


_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _sales(figures: SalesFigures) -> dict:
    return {
        "sales": figures.sales,
        "cost": figures.cost,
        "gross_margin": figures.margin,
        "gross_margin_pct": figures.margin_pct,
    }


@router.get("", response_model=Summary360Response, summary="Resumen 360 of a period")
@inject
async def summary(
    year: int | None = _YEAR,
    month: int | None = _MONTH,
    co: str | None = _CO,
    category: str | None = _GROUP,
    subcategory: str | None = _GROUP,
    line: str | None = _GROUP,
    manufacturer: str | None = _MANUFACTURER,
    supplier: str | None = _SUPPLIER,
    channel: str | None = _CHANNEL,
    service: Summary360Service = _service,
) -> Summary360Response:
    """Stock, days of inventory, committed and net capital, payables, sales, pending orders,
    purchases, the margins of the month and the period, and the stock against the cost of sales
    month by month. What still waits for a rule comes in ``to_define``."""

    filters = service.filters(
        year=year,
        month=month,
        co=co,
        category=category,
        subcategory=subcategory,
        line=line,
        manufacturer=manufacturer,
        supplier=supplier,
        channel=channel,
    )
    result = await service.summary(filters)
    data = result.summary
    stock = data.stock
    owed = data.payables
    net = data.net_capital
    return Summary360Response(
        period=PeriodResponse(
            since=filters.since,
            until=filters.until,
            days=data.days,
            year=filters.year,
            month=filters.month,
        ),
        filters=AppliedFilters(
            co=filters.co,
            category=filters.category,
            subcategory=filters.subcategory,
            line=filters.line,
            manufacturer=filters.manufacturer,
            supplier=filters.supplier,
            channel=filters.channel,
            national=filters.national,
        ),
        stock=StockResponse(
            total=stock.total,
            sellable=stock.sellable,
            not_sellable=stock.total - stock.sellable,
            cutoff_date=stock.cutoff,
            as_of="hoy" if stock.month == service.today().replace(day=1) else "cierre",
        )
        if stock
        else None,
        inventory_days=data.inventory_days,
        committed_capital=CapitalResponse(
            total=data.committed_capital,
            stock=stock.total if stock else Decimal(0),
            pending_orders=data.pending_value,
        ),
        payables=PayablesResponse(
            value=owed.value, cutoff=owed.cutoff, payment_days=data.payment_days, scope="nacional"
        )
        if owed
        else None,
        net_capital=NetCapitalResponse(
            value=net,
            sellable=stock.sellable,
            payables=owed.value,
            payables_cutoff=owed.cutoff,
            note="El inventario va sin IVA y las cuentas por pagar con IVA.",
        )
        if net is not None and stock is not None and owed is not None
        else None,
        sales=SalesResponse(**_sales(data.sales)),
        pending_orders=PendingOrdersResponse(
            value=data.pending_value,
            lines=data.pending_lines,
            older_than_30_value=data.pending_old_value,
            read_at=data.pending_read_at,
        ),
        purchases=PurchasesResponse(net=data.purchases_net, imports=data.purchases_imports),
        margins=MarginsResponse(
            month=MarginColumn(
                label=f"{_MONTHS[data.month.month - 1].capitalize()} {data.month:%y}",
                since=data.month,
                until=filters.until,
                **_sales(data.month_sales),
            ),
            period=MarginColumn(
                label=f"{filters.since:%d/%m/%Y} a {filters.until:%d/%m/%Y}",
                since=filters.since,
                until=filters.until,
                **_sales(data.sales),
            ),
        ),
        monthly=[
            MonthResponse(
                month=point.month.strftime("%Y-%m"),
                closing_stock=point.closing_stock,
                cost_of_sales=point.cost_of_sales,
            )
            for point in data.monthly
        ],
        to_define=[
            ToDefineResponse(key=item.key, label=item.label, reason=item.reason)
            for item in TO_DEFINE
        ],
        warnings=result.warnings,
    )


__all__ = ["router"]
