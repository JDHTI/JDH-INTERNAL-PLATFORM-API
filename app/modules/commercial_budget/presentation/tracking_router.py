"""Endpoints of Seguimiento de ventas (``/sales-tracking``)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.commercial_budget.application.tracking import TrackingService
from app.modules.commercial_budget.domain.modules import TRACKING
from app.modules.commercial_budget.domain.tracking import FIELDS, MAX_ROWS
from app.modules.commercial_budget.presentation.router import (
    OptionsResponse,
    PeriodResponse,
    TotalsResponse,
    WindowResponse,
    board_response,
    period_response,
)
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal

router = APIRouter()
_GATE = Depends(require_permission(TRACKING))
_service = Depends(Provide[ApplicationContainer.v1_container.sales_tracking_service])
_principal = Depends(get_current_principal)
_PERIOD = Path(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Month, YYYY-MM")
_REPS = Query(default=[], description="Rep codes; ``sin-vendedor`` is the unassigned")
_TEAMS = Query(default=[], description="Blank is «(sin dato)»")
_REGIONALS = Query(default=[], description="Blank is «(sin dato)»")
_Value = Annotated[str, Field(max_length=300)]
_Name = Annotated[str, Field(min_length=1, max_length=40)]
Sort = Literal[
    "net",
    "last_year_net",
    "variation",
    "margin",
    "last_year_margin",
    "average_net",
    "quantity",
    "references",
    "customers",
    "suppliers",
    "label",
]


class TrackingPermissionsResponse(BaseModel):
    can_read: bool
    scope: Literal["all", "team", "mine", "none"]


class FieldResponse(BaseModel):
    """A field to use as a level or a filter. ``group``: Venta, Cliente, Vendedor, Proveedor or
    Producto."""

    key: str
    label: str
    group: str


class MeasuresResponse(BaseModel):
    """The figures of a row: ``net`` before VAT without commercial discounts, margins not
    recomposed (fractions). The average of a business day is ``net`` over the business days
    elapsed, the same pace of the budget."""

    net: Decimal
    last_year_net: Decimal
    # net / last_year_net − 1; null without a sale last year.
    variation: Decimal | None
    margin: Decimal | None
    last_year_margin: Decimal | None
    # The sale of the three months before ÷ the ones the row sold (``average_months``).
    average_net: Decimal
    average_months: int
    quantity: Decimal
    last_year_quantity: Decimal
    # With a positive net sale in the month: distinct references, customer branches (as the
    # budget counts customers) and commercial suppliers.
    references: int
    last_year_references: int
    customers: int
    last_year_customers: int
    suppliers: int
    last_year_suppliers: int


class LevelRowResponse(MeasuresResponse):
    # What to send back in ``path`` or in a filter; blank is «(sin dato)».
    value: str
    label: str


class LevelResponse(BaseModel):
    # The field of ``items``; null when no level was asked.
    level: str | None
    items: list[LevelRowResponse]
    has_more: bool
    # Everything the filters leave: only on the first page of the first level.
    total: MeasuresResponse | None
    # Months of the cuts whose detail is not copied yet: their figures are missing, not zero.
    missing_months: list[str]
    # Closed before this module: the comparisons go by today's assignment of customers.
    comparisons_today: bool


class SummaryResponse(BaseModel):
    """The filtered reps against their budget, as the budget's totals."""

    period: PeriodResponse
    window: WindowResponse
    totals: TotalsResponse
    # The reps, teams and regionals of the person's scope.
    options: OptionsResponse
    sales_loaded_at: datetime | None
    missing_months: list[str]
    comparisons_today: bool


class FieldValueResponse(BaseModel):
    value: str
    label: str
    net: Decimal


class FilterItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: _Name
    values: list[_Value] = Field(min_length=1, max_length=500)


class LevelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Up to three fields in any order; the service names the wrong one.
    levels: list[_Name] = Field(default_factory=list, max_length=20)
    path: list[_Value] = Field(
        default_factory=list,
        max_length=3,
        description="Values of the levels above: [] reads the first level, one value the second",
    )
    filters: list[FilterItem] = Field(default_factory=list, max_length=20)
    sort: Sort = "net"
    descending: bool = True
    limit: int = Field(default=100, ge=1, le=MAX_ROWS)
    offset: int = Field(default=0, ge=0)


class OptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: _Name
    q: str | None = Field(default=None, max_length=100)
    filters: list[FilterItem] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=50, ge=1, le=MAX_ROWS)


def _by_field(items: list[FilterItem]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for item in items:
        found.setdefault(item.field, []).extend(item.values)
    return found


@router.get(
    "/permissions",
    response_model=TrackingPermissionsResponse,
    summary="Whether the caller reads Seguimiento de ventas, and which reps",
)
@inject
async def tracking_permissions(
    principal: Principal = _principal, service: TrackingService = _service
) -> TrackingPermissionsResponse:
    """Open to every session; the rest of the module answers 403 without the permission."""

    found = await service.permissions(principal)
    return TrackingPermissionsResponse(can_read=found.can_read, scope=found.scope)  # type: ignore[arg-type]


@router.get(
    "/fields",
    response_model=list[FieldResponse],
    summary="Fields to group and filter the sales by",
    dependencies=[_GATE],
)
async def tracking_fields() -> list[FieldResponse]:
    """Every field works as a level and as a filter."""

    return [FieldResponse(**asdict(item)) for item in FIELDS.values()]


@router.get(
    "/periods",
    response_model=list[PeriodResponse],
    summary="Months of the commercial budget",
    dependencies=[_GATE],
)
@inject
async def tracking_periods(
    principal: Principal = _principal, service: TrackingService = _service
) -> list[PeriodResponse]:
    """The budget's months, the newest first, with whether each one is closed."""

    return [
        period_response(item.period, item.is_current, item.is_finished)
        for item in await service.periods(principal)
    ]


@router.get(
    "/{period}/summary",
    response_model=SummaryResponse,
    summary="Progress of the reps against their budget",
    dependencies=[_GATE],
)
@inject
async def tracking_summary(
    period: str = _PERIOD,
    salesperson: list[str] = _REPS,
    team: list[str] = _TEAMS,
    regional: list[str] = _REGIONALS,
    principal: Principal = _principal,
    service: TrackingService = _service,
) -> SummaryResponse:
    """Sale, margin and customers of the month against the budget of the reps left by the
    filters (each takes several values). The budget is by rep: no other field narrows it."""

    found = await service.summary(
        principal,
        period,
        salespeople=[item for item in salesperson if item],
        teams=team,
        regionals=regional,
    )
    board = board_response(found.board)
    return SummaryResponse(
        period=board.period,
        window=board.window,
        totals=board.totals,
        options=board.options,
        sales_loaded_at=board.sales_loaded_at,
        missing_months=found.missing_months,
        comparisons_today=found.comparisons_today,
    )


@router.post(
    "/{period}/query",
    response_model=LevelResponse,
    summary="The month's sales grouped by the chosen fields, one level at a time",
    dependencies=[_GATE],
)
@inject
async def tracking_query(
    body: LevelRequest,
    period: str = _PERIOD,
    principal: Principal = _principal,
    service: TrackingService = _service,
) -> LevelResponse:
    """The rows of one level: ``levels`` are the fields in order and ``path`` the values opened
    above it. A row opens by asking again with its ``value`` added to ``path``. Only the sales of
    the caller's reps are read. 422 with more than three levels, a repeated or unknown field, or
    a path as long as the levels."""

    found = await service.query(
        principal,
        period,
        body.levels,
        path=body.path,
        filters=_by_field(body.filters),
        sort=body.sort,
        descending=body.descending,
        limit=body.limit,
        offset=body.offset,
    )
    return LevelResponse(
        level=found.level,
        items=[
            LevelRowResponse(value=row.value, label=row.label, **asdict(row.measures))
            for row in found.rows
        ],
        has_more=found.has_more,
        total=MeasuresResponse(**asdict(found.total)) if found.total else None,
        missing_months=found.missing_months,
        comparisons_today=found.comparisons_today,
    )


@router.post(
    "/{period}/options",
    response_model=list[FieldValueResponse],
    summary="Values of a field to filter by",
    dependencies=[_GATE],
)
@inject
async def tracking_options(
    body: OptionsRequest,
    period: str = _PERIOD,
    principal: Principal = _principal,
    service: TrackingService = _service,
) -> list[FieldValueResponse]:
    """The values of a field with sales in the month or its comparisons, the ones that sold most
    first, under the other filters (its own is left out). ``q`` searches the name and the
    value. Only within the caller's reps."""

    found = await service.options(
        principal,
        period,
        body.field,
        search=body.q,
        filters=_by_field(body.filters),
        limit=body.limit,
    )
    return [FieldValueResponse(**asdict(item)) for item in found]
