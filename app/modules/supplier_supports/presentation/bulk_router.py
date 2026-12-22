"""Endpoints of the supports creation form and the bulk load.

Mounted at ``/supplier-supports`` *before* the main router: ``/form-schema`` would otherwise be
read as a support id.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel

from app.app_container import ApplicationContainer
from app.core.errors import InvalidInputError
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.supplier_supports.application.bulk import SupportBulkService
from app.modules.supplier_supports.application.bulk_jobs import (
    BulkJob,
    BulkOptions,
    SupportBulkJobs,
)
from app.modules.supplier_supports.domain import fields
from app.modules.supplier_supports.domain.bulk import BulkReport
from app.modules.supplier_supports.infrastructure.bulk_file import template_workbook
from app.modules.supplier_supports.presentation.router import SearchRequest

router = APIRouter(dependencies=[Depends(require_permission("apoyos"))])
_service = Depends(Provide[ApplicationContainer.v1_container.supplier_support_bulk_service])
_jobs = Depends(Provide[ApplicationContainer.v1_container.supplier_support_bulk_jobs])
_principal = Depends(get_current_principal)
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OnOverlap = Literal["vencer_anterior", "anular_anterior"]
_OverlapQuery = Annotated[
    OnOverlap | None,
    Query(description="Expire (vencer_anterior) or void (anular_anterior) what a row crosses"),
]


class RowIssueResponse(BaseModel):
    """A problem of one row of the file."""

    row_number: int
    field: str | None
    message: str


class PreviewRowResponse(BaseModel):
    """A row of the file and what it does: ``crear``, ``actualizar`` or ``sin_cambio``."""

    row_number: int
    supplier_code: str | None
    kind: str
    calc_method: str
    program: str | None
    customer_nit: str | None
    product_sku: str | None
    supplier_value: Decimal | None
    valid_from: date | None
    valid_to: date | None
    action: Literal["crear", "actualizar", "sin_cambio"]
    # The stored support it updates or leaves as it is.
    support_id: UUID | None


class MissingSupportResponse(BaseModel):
    """A stored support the file no longer brings."""

    support_id: UUID
    customer_nit: str | None
    product_sku: str | None
    valid_from: date | None
    valid_to: date | None
    # Whether the load closes it (``expire_missing`` and in force).
    expires: bool


class GlobalRowResponse(BaseModel):
    """A file row that creates a global support (no customer or no reference): ``position``
    is the row of the file."""

    position: int
    customer_scope: str
    customer_scope_label: str
    product_scope: str
    product_scope_label: str
    warning: str | None


class BulkReportResponse(BaseModel):
    """Result of a bulk load, simulated or applied."""

    applied: bool
    blocked: bool
    sheet: str
    header_row: int
    rows_read: int
    valid: int
    invalid: int
    errors: list[RowIssueResponse]
    errors_truncated: bool
    preview: list[PreviewRowResponse]
    mapped_columns: dict[str, list[str]]
    ignored_columns: list[str]
    profile_used: bool
    created: list[UUID]
    with_conflicts: int
    to_create: int
    to_update: int
    unchanged: int
    missing: int
    to_expire: int
    missing_preview: list[MissingSupportResponse]
    updated: list[UUID]
    expired: list[UUID]
    # The load's trace id once applied (``supplier_support_loads``, ``carga_id`` in the DWH).
    load_id: UUID | None
    # A big load reaches the DWH from this moment (its quiet hours); null = right away.
    publish_not_before: datetime | None
    # Rules v2: stored supports expired or voided (crossed with `on_overlap`, or
    # «Validación» = No), rows a blank «Validación» skipped, supports born from groups.
    to_retire: int = 0
    retired: list[UUID] = []
    skipped: int = 0
    group_supports: int = 0
    # Applied: the DWH cost is assigned by the load itself, in the same transaction. Supports
    # of the file (with a JDH SKU) that got a cost, and those the DWH has no cost for.
    costs_assigned: int = 0
    costs_missing: int = 0
    # Partial load (`skip_invalid`, 2026-12-09): file rows that load (or loaded, once
    # `applied`) and rows left out for their errors; with rows left out `expire_missing`
    # closes nothing (`expire_missing_skipped`).
    skip_invalid: bool = False
    rows_to_apply: int = 0
    excluded_rows: int = 0
    expire_missing_skipped: bool = False
    # A background load (`/bulk/jobs`) with errors: `GET /bulk/jobs/{id}/errors` downloads the
    # rows with errors (always false in the direct `/bulk`).
    has_errors_file: bool = False
    # Rows that create or change a support whose end date already passed (2026-12-18): they
    # load, but the UI asks «¿subirlos igualmente?» before applying. The first row numbers.
    expired_rows: int = 0
    expired_row_numbers: list[int] = []
    # 2026-12-18: rows that create a global support (no NIT or group, or no SKU), the first
    # 50 listed. `global_confirmation_required`: there are some and `confirm_global` was not
    # sent; then nothing is written even with `apply=true` (`applied` stays false).
    global_rows: int = 0
    global_preview: list[GlobalRowResponse] = []
    global_confirmation_required: bool = False


_SkipInvalidQuery = Annotated[
    bool,
    Query(
        description="Load the rows without errors and leave out the others (with their "
        "reasons); without it one error blocks the whole load"
    ),
]
_ConfirmGlobalQuery = Annotated[
    bool,
    Query(
        description="The person confirmed the rows that create a global support (no NIT or "
        "group, or no SKU); without it a file with such rows is never written"
    ),
]


def _json_object(text: str | None, name: str) -> dict[str, Any]:
    if not text or not text.strip():
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidInputError(f"{name} debe ser un objeto JSON válido") from exc
    if not isinstance(value, dict):
        raise InvalidInputError(f"{name} debe ser un objeto JSON")
    return value


def _report(report: BulkReport) -> BulkReportResponse:
    return BulkReportResponse.model_validate(report, from_attributes=True)


@router.get("/form-schema", summary="Fields and rules of the creation form")
async def form_schema(_: Principal = _principal) -> dict[str, object]:
    """Fields (grouped, typed, with choices) and what each calc method requires or shows.

    The creation form renders from this, so a new field or method needs no UI release.
    """

    return fields.form_schema()


@router.get(
    "/bulk/template",
    summary="Bulk load template",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
@inject
async def bulk_template(
    supplier_code: str | None = Query(
        default=None,
        max_length=20,
        description="Follow the layout of this supplier's profile (its own headers, fixed "
        "columns left out)",
    ),
    full: bool = Query(
        default=False,
        description="Every field instead of the short general template",
    ),
    groups: bool = Query(
        default=False,
        description="The business-group upload: Grupo Empresarial instead of the customer",
    ),
    include_supports: bool = Query(
        default=False,
        description="Fill it with the supplier's supports in force or programmed, each with its "
        "«ID apoyo», to edit and upload again (needs supplier_code; managers only)",
    ),
    principal: Principal = _principal,
    service: SupportBulkService = _service,
) -> Response:
    """The bulk file as an ``.xlsx``: columns to fill (Clase, Tipo, Unidad, C.O., Unidad Negocio
    and Canal as dropdowns, dates checked), instructions and the valid values.

    With ``include_supports`` the general layout comes filled (``full``, ``groups`` and the
    supplier's profile do not apply). Uploaded back with ``POST /bulk``, a row updates the
    support of its ID; a later start date creates a new one and expires the previous the day
    before."""

    options = await service.supports.scope_choices()
    if include_supports:
        if not supplier_code or not supplier_code.strip():
            raise InvalidInputError("Elige el proveedor para descargar sus apoyos actuales")
        rows = await service.current_rows(principal, supplier_code)
        # Thousands of rows take seconds to write: in a thread, so the API keeps answering.
        content = await asyncio.to_thread(
            template_workbook, None, rows=rows, with_ids=True, scope_options=options
        )
        name = f"apoyos-{supplier_code.strip()}.xlsx"
    else:
        profile = await service.template_profile(supplier_code)
        content = template_workbook(profile, full, groups=groups, scope_options=options)
        name = "carga-apoyos.xlsx"
    return Response(
        content=content,
        media_type=_XLSX,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get(
    "/bulk/export",
    summary="Download a supplier's supports to validate",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
@inject
async def bulk_export(
    supplier_code: str = Query(min_length=1, max_length=20),
    principal: Principal = _principal,
    service: SupportBulkService = _service,
) -> Response:
    """The supplier's supports in force or programmed in the general template, with a
    «Validación» column (Sí / No) for the supplier to confirm them. Upload it back with
    ``POST /bulk``: Sí updates, No expires yesterday with the row's observation, blank skips.
    Managers only."""

    rows = await service.export_rows(principal, supplier_code)
    return Response(
        content=template_workbook(None, False, rows=rows, validation=True),
        media_type=_XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="apoyos-{supplier_code.strip()}.xlsx"'
        },
    )


@router.post(
    "/bulk/export/search",
    summary="Download the supports of a search in the load template",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
@inject
async def bulk_export_search(
    body: SearchRequest,
    principal: Principal = _principal,
    service: SupportBulkService = _service,
) -> Response:
    """Every support the master's search matches (the body of ``/search``: same filters and
    customers; paging and sorting ignored), in the full load template without «Validación»,
    to fix and upload again with ``POST /bulk``. Up to 20.000 supports. Managers only.

    Each row carries its «ID apoyo» (2026-12-22): changing other columns updates the support; a
    later start date creates a new one and expires the previous the day before."""

    rows = await service.export_filtered(principal, body.model_dump())
    options = await service.supports.scope_choices()
    content = await asyncio.to_thread(
        template_workbook, None, True, rows=rows, with_ids=True, scope_options=options
    )
    return Response(
        content=content,
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="apoyos-filtrados.xlsx"'},
    )


@router.post(
    "/bulk",
    response_model=BulkReportResponse,
    summary="Bulk load of supports from a file",
    description=(
        "multipart/form-data with `file` (.xlsx or .csv). Every row goes through the checks of "
        "a manual create and the load is all or nothing: one error blocks it, unless "
        "`skip_invalid=true` (the rows without errors load, the others are left out: "
        "`rows_to_apply`, `excluded_rows`; with rows left out `expire_missing` closes "
        "nothing). A simulation "
        "unless `apply=true`. Each row creates the support with its key (supplier, NIT, SKU, "
        "agreement, start date), updates it (only the columns the file brings) or leaves it "
        "as it is; stored supports of the same suppliers and classes the file no longer "
        "brings are reported, and closed the day before with `expire_missing=true`. "
        "`supplier_code` selects the supplier's profile (defaults, sheet, column names). "
        "`defaults` and `column_map` (JSON objects, as form fields) override it for this load: "
        '`{"kind": "tactico_cliente"}`, `{"supplier_value": ["% APOYO"]}`. '
        "Rules v2: a row that crosses a live support of the same class and scope is an error "
        "unless `on_overlap` (vencer_anterior / anular_anterior); a «Validación» column "
        "(download with data) loads Sí rows, expires No rows' supports and skips blank ones. "
        "Applied, the load assigns the DWH cost of every support of the file in the same "
        "transaction (`costs_assigned`, `costs_missing`); if the DWH cannot be read nothing is "
        "saved (503)."
    ),
)
@inject
async def bulk_load(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    supplier_code: str | None = Query(default=None, max_length=20),
    sheet: str | None = Query(default=None, max_length=100),
    expire_missing: bool = Query(default=False),
    on_overlap: _OverlapQuery = None,
    skip_invalid: _SkipInvalidQuery = False,
    confirm_global: _ConfirmGlobalQuery = False,
    defaults: str | None = Form(default=None),
    column_map: str | None = Form(default=None),
    principal: Principal = _principal,
    service: SupportBulkService = _service,
) -> BulkReportResponse:
    """Simulate the load of a file and, with ``apply`` and no errors (or ``skip_invalid``),
    write the rows with the DWH cost of each support (same transaction; without the DWH
    nothing is saved, 503). Rows that create a global support need ``confirm_global``."""

    return await _load(
        file,
        service,
        principal,
        apply,
        supplier_code,
        sheet,
        expire_missing,
        on_overlap,
        defaults,
        column_map,
        groups=False,
        skip_invalid=skip_invalid,
        confirm_global=confirm_global,
    )


@router.post(
    "/bulk/groups",
    response_model=BulkReportResponse,
    summary="Bulk load of supports by business group",
    description=(
        "Like `/bulk`, but every row names a business group (column Grupo Empresarial, no NIT): "
        "it becomes one support per active customer of the group, each with the group's name."
    ),
)
@inject
async def bulk_load_groups(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    supplier_code: str | None = Query(default=None, max_length=20),
    sheet: str | None = Query(default=None, max_length=100),
    on_overlap: _OverlapQuery = None,
    skip_invalid: _SkipInvalidQuery = False,
    confirm_global: _ConfirmGlobalQuery = False,
    defaults: str | None = Form(default=None),
    column_map: str | None = Form(default=None),
    principal: Principal = _principal,
    service: SupportBulkService = _service,
) -> BulkReportResponse:
    """Simulate or write a business-group file (with the DWH cost, as ``/bulk``)."""

    return await _load(
        file,
        service,
        principal,
        apply,
        supplier_code,
        sheet,
        False,
        on_overlap,
        defaults,
        column_map,
        groups=True,
        skip_invalid=skip_invalid,
        confirm_global=confirm_global,
    )


class BulkJobResponse(BaseModel):
    """A bulk load sent to the background: ``procesando``, then ``terminada`` with its report
    or ``fallida`` with the reason."""

    id: UUID
    status: Literal["procesando", "terminada", "fallida"]
    apply: bool
    groups: bool
    filename: str
    size_bytes: int
    supplier_code: str | None
    created_by: str
    created_at: datetime
    finished_at: datetime | None
    error: str | None
    report: BulkReportResponse | None


def _job(job: BulkJob) -> BulkJobResponse:
    return BulkJobResponse(
        id=job.id,
        status=job.status,  # type: ignore[arg-type]
        apply=job.apply,
        groups=job.groups,
        filename=job.filename,
        size_bytes=job.size_bytes,
        supplier_code=job.supplier_code,
        created_by=job.created_by,
        created_at=job.created_at,
        finished_at=job.finished_at,
        error=job.error,
        report=BulkReportResponse.model_validate(job.report) if job.report else None,
    )


@router.post(
    "/bulk/jobs",
    response_model=BulkJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Bulk load of supports in the background",
    description=(
        "The same load as `/bulk` (or `/bulk/groups` with `groups=true`), in the background "
        "(2026-12-04): a big file outlasts the 30 s the infrastructure proxy waits. Answers at "
        "once with the job `procesando`; ask `GET /bulk/jobs/{id}` until it is `terminada` "
        "(with the same report `/bulk` answers) or `fallida` (with the reason). Who does not "
        "manage the supports, an empty file or one over the size limit are refused at once."
    ),
)
@inject
async def bulk_job(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    groups: bool = Query(default=False, description="A business-group file (as /bulk/groups)"),
    supplier_code: str | None = Query(default=None, max_length=20),
    sheet: str | None = Query(default=None, max_length=100),
    expire_missing: bool = Query(default=False),
    on_overlap: _OverlapQuery = None,
    skip_invalid: _SkipInvalidQuery = False,
    confirm_global: _ConfirmGlobalQuery = False,
    defaults: str | None = Form(default=None),
    column_map: str | None = Form(default=None),
    principal: Principal = _principal,
    jobs: SupportBulkJobs = _jobs,
) -> BulkJobResponse:
    """Take the file and start the load in the background."""

    content = await file.read(jobs.bulk.max_upload_bytes + 1)
    job = await jobs.submit(
        principal,
        file.filename or "archivo",
        content,
        BulkOptions(
            apply=apply,
            supplier_code=supplier_code,
            sheet=sheet,
            defaults=_json_object(defaults, "defaults"),
            column_map=_json_object(column_map, "column_map"),
            # A business-group file never closes what it does not bring (as /bulk/groups).
            expire_missing=expire_missing and not groups,
            on_overlap=on_overlap,
            groups=groups,
            skip_invalid=skip_invalid,
            confirm_global=confirm_global,
        ),
    )
    return _job(job)


@router.get(
    "/bulk/jobs/{job_id}",
    response_model=BulkJobResponse,
    summary="A background bulk load and its report",
)
@inject
async def bulk_job_status(
    job_id: UUID,
    principal: Principal = _principal,
    jobs: SupportBulkJobs = _jobs,
) -> BulkJobResponse:
    """The load as it goes; its report once ``terminada``. Only for whoever sent it (or an
    administrator), for a day; 404 after that. One still ``procesando`` after 15 minutes was
    lost in a restart and shows as ``fallida``."""

    return _job(await jobs.get(principal, job_id))


@router.get(
    "/bulk/jobs/{job_id}/errors",
    summary="The rows with errors of a background bulk load",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
@inject
async def bulk_job_errors(
    job_id: UUID,
    principal: Principal = _principal,
    jobs: SupportBulkJobs = _jobs,
) -> Response:
    """An ``.xlsx`` with only the rows that had errors (2026-12-09): the file's own header and
    each row's cells as they came, plus «Errores» with all of the row's reasons. Fix them and
    upload the file again through the same load. For a ``terminada`` load whose report has
    ``has_errors_file``; only for whoever sent it (or an administrator), for a day; 404
    otherwise."""

    content = await jobs.errors(principal, job_id)
    return Response(
        content=content,
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="apoyos-filas-con-error.xlsx"'},
    )


async def _load(
    file: UploadFile,
    service: SupportBulkService,
    principal: Principal,
    apply: bool,
    supplier_code: str | None,
    sheet: str | None,
    expire_missing: bool,
    on_overlap: str | None,
    defaults: str | None,
    column_map: str | None,
    *,
    groups: bool,
    skip_invalid: bool = False,
    confirm_global: bool = False,
) -> BulkReportResponse:
    # One byte over the limit is enough for the service to reject the file.
    content = await file.read(service.max_upload_bytes + 1)
    report = await service.load(
        principal,
        file.filename or "archivo",
        content,
        apply=apply,
        supplier_code=supplier_code,
        sheet=sheet,
        defaults=_json_object(defaults, "defaults"),
        column_map=_json_object(column_map, "column_map"),
        expire_missing=expire_missing,
        on_overlap=on_overlap,
        groups=groups,
        skip_invalid=skip_invalid,
        confirm_global=confirm_global,
    )
    return _report(report)


__all__ = ["router"]
