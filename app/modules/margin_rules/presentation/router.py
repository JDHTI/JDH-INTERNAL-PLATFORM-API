"""Endpoints of Ajuste de márgenes (``/margin-rules``, module ``ajuste-margenes``).

Every change of a supplier margin or an exception recomputes the products' margins and
returns what the recompute did (``recompute``).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.margin_rules.application.service import MarginRulesService
from app.modules.margin_rules.domain.entities import (
    MAX_SKUS,
    SKU_CREATE,
    SKU_UNCHANGED,
    SKU_UPDATE,
    ExceptionInput,
    MarginException,
    RecomputeReport,
    RuleChange,
    SupplierImportReport,
    SupplierMargin,
)
from app.modules.margin_rules.infrastructure.suppliers_file import template

MODULE = "ajuste-margenes"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter()
_GATE = Depends(require_permission(MODULE))
_service = Depends(Provide[ApplicationContainer.v1_container.margin_rules_service])
_principal = Depends(get_current_principal)

Scope = Literal["sku", "grupo", "subcategoria", "categoria"]
Channel = Literal["food", "mayoristas", "masivo_food"]


class PermissionsResponse(BaseModel):
    can_read: bool
    can_manage: bool


class RecomputeResponse(BaseModel):
    # Products read, products whose margins changed, active products without supplier margins.
    products: int
    changed: int
    without_supplier: int
    # False until the rules are live: ``changed`` is what would change; nothing was written.
    applied: bool


class SupplierMarginResponse(BaseModel):
    supplier_code: str
    supplier_name: str | None
    # Fractions: 0.18 is 18 %. ``None``: no margin for that channel.
    food: Decimal | None
    mayoristas: Decimal | None
    masivo_food: Decimal | None
    market: Decimal | None
    note: str | None
    updated_by: str | None
    updated_at: datetime | None


class ExceptionResponse(BaseModel):
    id: UUID
    # ``None``: a general exception (any supplier).
    supplier_code: str | None
    scope: Scope
    value: str
    # ``None``: Food Service, Mayoristas and Masivo Food.
    channel: Channel | None
    margin: Decimal
    note: str | None
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime


class UnconfiguredResponse(BaseModel):
    # ``None``: products without a supplier in the master.
    supplier_code: str | None
    supplier_name: str | None
    active_products: int


class ChangeResponse(BaseModel):
    id: UUID
    entity: Literal["proveedor", "excepcion", "recalculo", "activacion"]
    ref: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor: str
    at: datetime


class OverviewResponse(BaseModel):
    suppliers: list[SupplierMarginResponse]
    exceptions: list[ExceptionResponse]
    unconfigured: list[UnconfiguredResponse]
    changes: list[ChangeResponse]
    can_manage: bool
    # False until BI turns the rules on (POST /activate): no product margin is written before.
    is_live: bool


class SupplierRequest(BaseModel):
    """A margin as a fraction (0.18) or in points (18); ``None`` or 0 clears it."""

    food: Decimal | str | None = None
    mayoristas: Decimal | str | None = None
    masivo_food: Decimal | str | None = None
    market: Decimal | str | None = None
    note: str | None = Field(default=None, max_length=1000)


class SupplierSavedResponse(BaseModel):
    supplier: SupplierMarginResponse
    recompute: RecomputeResponse


class ExceptionRequest(BaseModel):
    supplier_code: str | None = Field(default=None, max_length=20)
    scope: str = Field(min_length=1, max_length=20)
    value: str = Field(min_length=1, max_length=300)
    channel: str | None = Field(default=None, max_length=20)
    margin: Decimal | str
    note: str | None = Field(default=None, max_length=1000)

    def to_input(self) -> ExceptionInput:
        return ExceptionInput(
            self.supplier_code, self.scope, self.value, self.channel, self.margin, self.note
        )


class ExceptionSavedResponse(BaseModel):
    exception: ExceptionResponse
    recompute: RecomputeResponse


class SkuExceptionsRequest(BaseModel):
    """One condition for many references of a supplier."""

    supplier_code: str = Field(min_length=1, max_length=20)
    skus: list[str] = Field(min_length=1, max_length=MAX_SKUS * 2)
    channel: str | None = Field(default=None, max_length=20)
    margin: Decimal | str
    note: str | None = Field(default=None, max_length=1000)


class SkuExceptionResponse(BaseModel):
    sku: str
    action: Literal["crear", "actualizar", "sin_cambio"]
    # The margin of the exception it already had, when it is updated or left as it is.
    previous_margin: Decimal | None


class SkuRejectedResponse(BaseModel):
    sku: str
    reason: str


class SkuExceptionsResponse(BaseModel):
    applied: bool
    created: int
    updated: int
    unchanged: int
    items: list[SkuExceptionResponse]
    rejected: list[SkuRejectedResponse]
    # Only when something was saved.
    recompute: RecomputeResponse | None


class SupplierChangeResponse(BaseModel):
    supplier_code: str
    supplier_name: str | None
    before: SupplierMarginResponse | None
    after: SupplierMarginResponse


class ImportResponse(BaseModel):
    applied: bool
    rows_read: int
    changes: list[SupplierChangeResponse]
    unchanged: int
    # Codes of the file that are not in the commercial master: skipped.
    unknown_codes: list[str]
    # A code twice with different margins: the first row was taken.
    conflicts: list[str]
    issues: list[str]
    recompute: RecomputeResponse | None


def _recompute(report: RecomputeReport) -> RecomputeResponse:
    return RecomputeResponse(
        products=report.products,
        changed=report.changed,
        without_supplier=report.without_supplier,
        applied=report.applied,
    )


def _supplier(item: SupplierMargin) -> SupplierMarginResponse:
    return SupplierMarginResponse(
        supplier_code=item.supplier_code,
        supplier_name=item.supplier_name,
        food=item.food,
        mayoristas=item.mayoristas,
        masivo_food=item.masivo_food,
        market=item.market,
        note=item.note,
        updated_by=item.updated_by,
        updated_at=item.updated_at,
    )


def _exception(item: MarginException) -> ExceptionResponse:
    return ExceptionResponse(
        id=item.id,
        supplier_code=item.supplier_code,
        scope=item.scope,
        value=item.value,
        channel=item.channel,
        margin=item.margin,
        note=item.note,
        created_by=item.created_by,
        created_at=item.created_at,
        updated_by=item.updated_by,
        updated_at=item.updated_at,
    )


def _change(item: RuleChange) -> ChangeResponse:
    return ChangeResponse(
        id=item.id,
        entity=item.entity,
        ref=item.ref,
        before=item.before,
        after=item.after,
        actor=item.actor,
        at=item.at,
    )


def _import(report: SupplierImportReport) -> ImportResponse:
    return ImportResponse(
        applied=report.applied,
        rows_read=report.rows_read,
        changes=[
            SupplierChangeResponse(
                supplier_code=item.supplier_code,
                supplier_name=item.supplier_name,
                before=_supplier(item.before) if item.before else None,
                after=_supplier(item.after),
            )
            for item in report.changes
        ],
        unchanged=report.unchanged,
        unknown_codes=report.unknown_codes,
        conflicts=report.conflicts,
        issues=report.issues,
        recompute=_recompute(report.recompute) if report.recompute else None,
    )


@router.get("/permissions", response_model=PermissionsResponse, summary="What the caller may do")
@inject
async def permissions(
    principal: Principal = _principal, service: MarginRulesService = _service
) -> PermissionsResponse:
    """Open to everyone: ``false`` when the caller has no access (no 403)."""

    return PermissionsResponse(
        can_read=await service.can_read(principal), can_manage=await service.can_manage(principal)
    )


@router.get(
    "",
    dependencies=[_GATE],
    response_model=OverviewResponse,
    summary="Supplier margins, exceptions, unconfigured suppliers and the latest changes",
)
@inject
async def overview(
    principal: Principal = _principal, service: MarginRulesService = _service
) -> OverviewResponse:
    result = await service.overview(principal)
    return OverviewResponse(
        suppliers=[_supplier(item) for item in result.suppliers],
        exceptions=[_exception(item) for item in result.exceptions],
        unconfigured=[
            UnconfiguredResponse(
                supplier_code=item.supplier_code,
                supplier_name=item.supplier_name,
                active_products=item.active_products,
            )
            for item in result.unconfigured
        ],
        changes=[_change(item) for item in result.changes],
        can_manage=result.can_manage,
        is_live=result.is_live,
    )


@router.get(
    "/options",
    dependencies=[_GATE],
    response_model=list[str],
    summary="Values of a scope among the products, for the exception form",
)
@inject
async def options(
    scope: Scope,
    supplier_code: str | None = Query(default=None, max_length=20),
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> list[str]:
    """Distinct categories, subcategories, groups or SKUs (of a supplier, when given)."""

    return await service.scope_values(principal, scope, supplier_code)


@router.put(
    "/suppliers/{supplier_code}",
    dependencies=[_GATE],
    response_model=SupplierSavedResponse,
    summary="Set a supplier's margins and recompute",
)
@inject
async def set_supplier(
    supplier_code: str,
    body: SupplierRequest,
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> SupplierSavedResponse:
    """``manage`` only. 404 when the supplier is not in the commercial master; 422 on a margin
    that is not one."""

    values = body.model_dump(exclude={"note"})
    supplier, report = await service.set_supplier(principal, supplier_code, values, body.note)
    return SupplierSavedResponse(supplier=_supplier(supplier), recompute=_recompute(report))


@router.get(
    "/suppliers/template",
    dependencies=[_GATE],
    summary="The supplier margins template (.xlsx)",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
@inject
async def supplier_template(
    principal: Principal = _principal, service: MarginRulesService = _service
) -> Response:
    """Every commercial supplier with its current margins, in the margin master's layout."""

    suppliers, names = await service.supplier_template(principal)
    return Response(
        content=template(suppliers, names),
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="margen-proveedor.xlsx"'},
    )


@router.post(
    "/suppliers/import",
    dependencies=[_GATE],
    response_model=ImportResponse,
    summary="Load supplier margins from a file",
    description=(
        "multipart/form-data with `file` (.xlsx): the template or the margin master itself "
        "(sheet «Margen Proveedor»). A simulation unless `apply=true`."
    ),
)
@inject
async def import_suppliers(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> ImportResponse:
    content = await file.read(service.max_upload_bytes + 1)
    return _import(await service.import_suppliers(principal, file.filename, content, apply))


@router.post(
    "/exceptions",
    dependencies=[_GATE],
    response_model=ExceptionSavedResponse,
    status_code=201,
    summary="Add an exception and recompute",
)
@inject
async def create_exception(
    body: ExceptionRequest,
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> ExceptionSavedResponse:
    """``manage`` only. 409 when an active exception has the same supplier, scope, value and
    channel; 422 when no product matches it."""

    created, report = await service.create_exception(principal, body.to_input())
    return ExceptionSavedResponse(exception=_exception(created), recompute=_recompute(report))


@router.post(
    "/exceptions/skus",
    dependencies=[_GATE],
    response_model=SkuExceptionsResponse,
    summary="One condition for many references: create or update their exceptions",
)
@inject
async def save_sku_exceptions(
    body: SkuExceptionsRequest,
    apply: bool = Query(default=False),
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> SkuExceptionsResponse:
    """``manage`` only. A simulation unless ``apply=true``. Each reference is its own
    exception: created, or updated when it has an active one for the same channel. The ones
    in ``rejected`` (unknown, or of another supplier) are left out and the rest is saved
    together, with one recompute."""

    report = await service.save_sku_exceptions(
        principal,
        supplier_code=body.supplier_code,
        skus=body.skus,
        channel=body.channel,
        margin=body.margin,
        note=body.note,
        apply=apply,
    )
    return SkuExceptionsResponse(
        applied=report.applied,
        created=report.count(SKU_CREATE),
        updated=report.count(SKU_UPDATE),
        unchanged=report.count(SKU_UNCHANGED),
        items=[
            SkuExceptionResponse(
                sku=item.sku,
                action=item.action,  # type: ignore[arg-type]
                previous_margin=item.previous_margin,
            )
            for item in report.items
        ],
        rejected=[
            SkuRejectedResponse(sku=item.sku, reason=item.reason or "") for item in report.rejected
        ],
        recompute=_recompute(report.recompute) if report.recompute else None,
    )


@router.put(
    "/exceptions/{exception_id}",
    dependencies=[_GATE],
    response_model=ExceptionSavedResponse,
    summary="Change an exception and recompute",
)
@inject
async def update_exception(
    exception_id: UUID,
    body: ExceptionRequest,
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> ExceptionSavedResponse:
    updated, report = await service.update_exception(principal, exception_id, body.to_input())
    return ExceptionSavedResponse(exception=_exception(updated), recompute=_recompute(report))


@router.delete(
    "/exceptions/{exception_id}",
    dependencies=[_GATE],
    response_model=RecomputeResponse,
    summary="Remove an exception and recompute",
)
@inject
async def delete_exception(
    exception_id: UUID,
    principal: Principal = _principal,
    service: MarginRulesService = _service,
) -> RecomputeResponse:
    """The exception stays in the history; its products go back to the next rule."""

    return _recompute(await service.delete_exception(principal, exception_id))


@router.post(
    "/activate",
    dependencies=[_GATE],
    response_model=RecomputeResponse,
    summary="Turn the rules on and write every product's margins",
)
@inject
async def activate(
    principal: Principal = _principal, service: MarginRulesService = _service
) -> RecomputeResponse:
    """``manage`` only. Until this call no product margin is written: load the suppliers
    first (``/suppliers/import``), check the simulation, then turn the rules on."""

    return _recompute(await service.activate(principal))


@router.post(
    "/recompute",
    dependencies=[_GATE],
    response_model=RecomputeResponse,
    summary="Recompute every product's margins now",
)
@inject
async def recompute(
    principal: Principal = _principal, service: MarginRulesService = _service
) -> RecomputeResponse:
    """``manage`` only. The products sync and every change already recompute; this is for
    checking after a manual load."""

    return _recompute(await service.recompute_now(principal))
