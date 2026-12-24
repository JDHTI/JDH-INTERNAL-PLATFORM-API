"""Endpoints of the SIG formats (``/formats``, modules ``formatos`` and ``gestion-formatos``).

Every route asks ``read`` of either key except ``GET /permissions``, which answers ``false``
instead of 403. The service decides who registers (``formatos: manage``) and who administers
(``gestion-formatos: manage``).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.core.errors import InvalidInputError
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.sig_formats.application.service import (
    ImportPreview,
    IndicatorPeriod,
    InspectionInput,
    SigFormatService,
    Upload,
)
from app.modules.sig_formats.domain.entities import (
    Format,
    FormatActivity,
    FormatVersion,
    Inspection,
    InspectionFile,
    InspectionImport,
)
from app.modules.sig_formats.domain.indicator import (
    CHEMICAL,
    ELECTRONIC,
    NOT_RECYCLABLE,
    ORGANIC,
    RECYCLABLE,
    SANITARY,
    SPECIAL,
    Figures,
)
from app.modules.sig_formats.domain.ports import InspectionFilters

MODULE = "formatos"
MANAGE_MODULE = "gestion-formatos"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter()
gated = APIRouter(
    prefix="/formats", dependencies=[Depends(require_permission(MODULE, MANAGE_MODULE))]
)
_service = Depends(Provide[ApplicationContainer.v1_container.sig_format_service])
_principal = Depends(get_current_principal)


# --- Responses ---


class PermissionsResponse(BaseModel):
    can_read: bool
    # Fill inspections (``formatos: manage``).
    can_register: bool
    # Original sheets, history and voids (``gestion-formatos: manage``).
    can_manage: bool


class VersionResponse(BaseModel):
    version: str
    issued_on: date
    is_current: bool
    # The original sheet kept in the document manager; ``None`` uses the one of the API.
    template_document_id: UUID | None
    template_filename: str | None


class FormatSummaryResponse(BaseModel):
    """A format as the menu shows it: Formatos › Inspecciones › Extintores."""

    id: UUID
    code: str
    slug: str
    # The area that owns it; its menu is the only one that shows an exclusive format.
    area_slug: str
    is_exclusive: bool
    name: str
    short_name: str
    process_code: str
    process_name: str
    category: str
    category_label: str
    # ``indicador`` is computed from other formats (P.34.F.03): it has no form to fill.
    kind: Literal["inspeccion", "indicador"]
    description: str | None
    icon: str | None
    version: str
    issued_on: date
    inspections: int
    last_inspected_on: date | None
    can_import: bool


class FormatResponse(FormatSummaryResponse):
    """A format with the form of its current version and every version."""

    definition: dict[str, Any]
    versions: list[VersionResponse]
    # What the caller may do with this format, by the area that owns it.
    can_register: bool
    can_manage: bool


class FileResponse(BaseModel):
    document_id: UUID
    name: str
    # ``soporte`` (photo, signed sheet) or ``original`` (the historical workbook).
    kind: Literal["soporte", "original"]
    uploaded_by: str
    created_at: datetime


class InspectionSummaryResponse(BaseModel):
    id: UUID
    consecutive: str
    number: int
    format_id: UUID
    format_code: str
    version: str
    inspected_on: date
    site: str | None
    subject: str | None
    inspector_name: str
    ok_count: int
    bad_count: int
    na_count: int
    score: Decimal | None
    source: Literal["app", "importacion"]
    registered_by_email: str
    registered_by_name: str | None
    registered_at: datetime
    voided_at: datetime | None
    void_reason: str | None
    files: int


class InspectionFormatResponse(BaseModel):
    code: str
    slug: str
    name: str
    short_name: str
    process_code: str
    process_name: str
    version: str
    issued_on: date


class InspectionResponse(InspectionSummaryResponse):
    """An inspection with its answers and the form of the version it was filled with."""

    header: dict[str, Any]
    sections: dict[str, Any]
    observations: str | None
    voided_by: str | None
    import_id: UUID | None
    file_list: list[FileResponse]
    format: InspectionFormatResponse
    definition: dict[str, Any]
    can_attach: bool


class InspectionPageResponse(BaseModel):
    items: list[InspectionSummaryResponse]
    total: int
    page: int
    size: int


class LinkResponse(BaseModel):
    url: str
    filename: str
    expires_in: int


class PreviewRowResponse(BaseModel):
    sheet: str
    label: str
    inspected_on: date | None
    inspector_name: str | None
    site: str | None
    score: Decimal | None
    bad_count: int
    answered: int
    # Why the inspection would be skipped; ``None`` when it loads.
    error: str | None


class ImportPreviewResponse(BaseModel):
    rows: list[PreviewRowResponse]
    issues: list[str]
    # The version printed in the workbook, and the one the inspections are loaded with.
    source_version: str | None
    version: str
    loadable: int


class ImportResponse(BaseModel):
    id: UUID
    filename: str
    document_id: UUID | None
    source_version: str | None
    created: int
    skipped: int
    issues: list[str]
    imported_by_email: str
    imported_by_name: str | None
    created_at: datetime


class ImportResultResponse(ImportResponse):
    inspections: list[InspectionSummaryResponse]


class IndicatorFiguresResponse(BaseModel):
    """Kg by category, their totals and the indicators as a percentage of the total generated.

    ``None`` percentages mean nothing was generated. ``sin_indicador_pct`` is the share of
    especiales and químicos líquidos, which no indicator of the sheet takes: the five add 100 %.
    """

    aprovechable_kg: Decimal
    no_aprovechable_kg: Decimal
    organico_kg: Decimal
    total_no_aprovechable_kg: Decimal
    total_no_peligroso_kg: Decimal
    biosanitario_kg: Decimal
    especiales_kg: Decimal
    quimicos_kg: Decimal
    total_especiales_quimicos_kg: Decimal
    raee_kg: Decimal
    total_otros_peligrosos_kg: Decimal
    total_kg: Decimal
    incineracion_pct: Decimal | None
    aprovechable_pct: Decimal | None
    relleno_sanitario_pct: Decimal | None
    otro_sistema_pct: Decimal | None
    sin_indicador_pct: Decimal | None


class IndicatorMonthResponse(IndicatorFiguresResponse):
    # ``AAAA-MM``.
    month: str


class IndicatorSiteResponse(IndicatorFiguresResponse):
    site: str | None


class IndicatorRowResponse(IndicatorFiguresResponse):
    """A date, site and area of origin, with the residues weighed by category."""

    day: date
    site: str | None
    area: str | None
    residues: dict[str, list[str]]


class IndicatorSourceResponse(BaseModel):
    code: str
    slug: str
    short_name: str
    inspections: int


class IndicatorResponse(BaseModel):
    date_from: date
    date_to: date
    site: str | None
    sources: list[IndicatorSourceResponse]
    totals: IndicatorFiguresResponse
    months: list[IndicatorMonthResponse]
    sites: list[IndicatorSiteResponse]
    rows: list[IndicatorRowResponse]
    # Kg of historical rows whose residue could not be read: in no figure.
    unclassified_kg: Decimal


# --- Requests ---


class InspectionRequest(BaseModel):
    """An inspection filled in the app with the current version of the format."""

    inspected_on: date
    header: dict[str, Any] = Field(default_factory=dict)
    sections: dict[str, Any] = Field(default_factory=dict)
    # Who inspected, when it is not who registers (defaults to the caller's name).
    inspector_name: str | None = Field(default=None, max_length=200)
    observations: str | None = Field(default=None, max_length=4000)


class VoidRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


# --- Mapping ---


def _summary(fmt: Format, activity: FormatActivity, can_import: bool) -> dict[str, Any]:
    current = fmt.current
    assert current is not None
    return {
        "id": fmt.id,
        "code": fmt.code,
        "slug": fmt.slug,
        "area_slug": fmt.area_slug,
        "is_exclusive": fmt.is_exclusive,
        "name": fmt.name,
        "short_name": fmt.short_name,
        "process_code": fmt.process_code,
        "process_name": fmt.process_name,
        "category": fmt.category,
        "category_label": fmt.category_label,
        "kind": "indicador" if current.definition.sources else "inspeccion",
        "description": fmt.description,
        "icon": fmt.icon,
        "version": current.version,
        "issued_on": current.issued_on,
        "inspections": activity.inspections,
        "last_inspected_on": activity.last_inspected_on,
        "can_import": can_import,
    }


def _version(version: FormatVersion) -> VersionResponse:
    return VersionResponse(
        version=version.version,
        issued_on=version.issued_on,
        is_current=version.is_current,
        template_document_id=version.template_document_id,
        template_filename=version.template_filename,
    )


def _file(file: InspectionFile) -> FileResponse:
    return FileResponse(
        document_id=file.document_id,
        name=file.name,
        kind=file.kind,  # type: ignore[arg-type]
        uploaded_by=file.uploaded_by,
        created_at=file.created_at,
    )


def _inspection_fields(item: Inspection) -> dict[str, Any]:
    return {
        "id": item.id,
        "consecutive": item.consecutive,
        "number": item.number,
        "format_id": item.format_id,
        "format_code": item.format_code,
        "version": item.version,
        "inspected_on": item.inspected_on,
        "site": item.site,
        "subject": item.subject,
        "inspector_name": item.inspector_name,
        "ok_count": item.ok_count,
        "bad_count": item.bad_count,
        "na_count": item.na_count,
        "score": item.score,
        "source": item.source,
        "registered_by_email": item.registered_by_email,
        "registered_by_name": item.registered_by_name,
        "registered_at": item.registered_at,
        "voided_at": item.voided_at,
        "void_reason": item.void_reason,
        "files": len(item.files),
    }


def _summary_inspection(item: Inspection) -> InspectionSummaryResponse:
    return InspectionSummaryResponse(**_inspection_fields(item))


def _import(batch: InspectionImport) -> dict[str, Any]:
    return {
        "id": batch.id,
        "filename": batch.filename,
        "document_id": batch.document_id,
        "source_version": batch.source_version,
        "created": batch.created,
        "skipped": batch.skipped,
        "issues": list(batch.issues),
        "imported_by_email": batch.imported_by_email,
        "imported_by_name": batch.imported_by_name,
        "created_at": batch.created_at,
    }


def _figures(found: Figures) -> dict[str, Any]:
    return {
        "aprovechable_kg": found.of(RECYCLABLE),
        "no_aprovechable_kg": found.of(NOT_RECYCLABLE),
        "organico_kg": found.of(ORGANIC),
        "total_no_aprovechable_kg": found.not_recyclable_total,
        "total_no_peligroso_kg": found.non_hazardous_total,
        "biosanitario_kg": found.of(SANITARY),
        "especiales_kg": found.of(SPECIAL),
        "quimicos_kg": found.of(CHEMICAL),
        "total_especiales_quimicos_kg": found.special_chemical_total,
        "raee_kg": found.of(ELECTRONIC),
        "total_otros_peligrosos_kg": found.other_hazardous_total,
        "total_kg": found.total,
        "incineracion_pct": found.incineration,
        "aprovechable_pct": found.recycling,
        "relleno_sanitario_pct": found.landfill,
        "otro_sistema_pct": found.other_system,
        "sin_indicador_pct": found.without_indicator,
    }


def _workbook(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type=_XLSX,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


async def _upload(request: Request, limit: int) -> tuple[Upload, dict[str, str]]:
    form = await request.form(max_files=1, max_fields=5)
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        raise InvalidInputError("Adjunta el archivo en el campo «file»")
    content = await file.read(limit + 1)
    fields = {key: str(value) for key, value in form.items() if isinstance(value, str)}
    return Upload(filename=file.filename or "archivo", content=content), fields


def _fallback(fields: dict[str, str]) -> date | None:
    raw = (fields.get("fallback_date") or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise InvalidInputError("La fecha por defecto debe ser AAAA-MM-DD") from exc


# --- Endpoints ---


@router.get("/formats/permissions", response_model=PermissionsResponse)
@inject
async def permissions(
    area: str | None = Query(default=None, max_length=50),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> PermissionsResponse:
    """What the caller may do in Formatos, in any area or in ``area``; never 403."""

    found = await service.permissions(principal, area)
    return PermissionsResponse(
        can_read=found.can_read, can_register=found.can_register, can_manage=found.can_manage
    )


@gated.get("", response_model=list[FormatSummaryResponse])
@inject
async def list_formats(
    area: str | None = Query(default=None, max_length=50),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> list[FormatSummaryResponse]:
    """The active formats for the menu, grouped by process and category in this order.

    ``area`` leaves only the formats of that area's menu; without it, every format the caller
    sees.
    """

    rows = await service.list_formats(principal, area)
    return [
        FormatSummaryResponse(**_summary(fmt, activity, service.workbooks.supports(fmt.code)))
        for fmt, activity in rows
    ]


@gated.get("/sites", response_model=list[str])
@inject
async def sites(
    principal: Principal = _principal, service: SigFormatService = _service
) -> list[str]:
    """The active sites, offered as «sede»."""

    return await service.sites(principal)


def _filters(
    date_from: date | None,
    date_to: date | None,
    site: str | None,
    q: str | None,
    source: str | None,
    include_void: bool,
    only_with_findings: bool,
) -> InspectionFilters:
    return InspectionFilters(
        date_from=date_from,
        date_to=date_to,
        site=site or None,
        text=q or None,
        source=source,
        include_void=include_void,
        only_with_findings=only_with_findings,
    )


@gated.get("/inspections", response_model=InspectionPageResponse)
@inject
async def list_all_inspections(
    area: str | None = Query(default=None, max_length=50),
    date_from: date | None = None,
    date_to: date | None = None,
    site: str | None = Query(default=None, max_length=150),
    q: str | None = Query(default=None, max_length=100),
    source: Literal["app", "importacion"] | None = None,
    include_void: bool = False,
    only_with_findings: bool = False,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> InspectionPageResponse:
    """Inspections of every format the caller sees (or of ``area``), latest inspected first."""

    result = await service.list_inspections(
        principal,
        None,
        _filters(date_from, date_to, site, q, source, include_void, only_with_findings),
        page,
        size,
        area,
    )
    return InspectionPageResponse(
        items=[_summary_inspection(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@gated.get("/inspections/{inspection_id}", response_model=InspectionResponse)
@inject
async def get_inspection(
    inspection_id: UUID, principal: Principal = _principal, service: SigFormatService = _service
) -> InspectionResponse:
    """An inspection with its answers, files and the form it was filled with."""

    inspection, fmt, version = await service.get_inspection(principal, inspection_id)
    permissions = await service.format_permissions(principal, fmt)
    can_attach = not inspection.is_void and (
        permissions.can_manage
        or (permissions.can_register and inspection.registered_by_id == principal.user_id)
    )
    return InspectionResponse(
        **_inspection_fields(inspection),
        header=inspection.header,
        sections=inspection.sections,
        observations=inspection.observations,
        voided_by=inspection.voided_by,
        import_id=inspection.import_id,
        file_list=[_file(item) for item in inspection.files],
        format=InspectionFormatResponse(
            code=fmt.code,
            slug=fmt.slug,
            name=fmt.name,
            short_name=fmt.short_name,
            process_code=fmt.process_code,
            process_name=fmt.process_name,
            version=version.version,
            issued_on=version.issued_on,
        ),
        definition=dict(version.definition.raw),
        can_attach=can_attach,
    )


@gated.get("/inspections/{inspection_id}/workbook")
@inject
async def export_inspection(
    inspection_id: UUID, principal: Principal = _principal, service: SigFormatService = _service
) -> Response:
    """The inspection written on the original Excel sheet of its version."""

    content, filename = await service.export(principal, inspection_id)
    return _workbook(content, filename)


@gated.post("/inspections/{inspection_id}/void", response_model=InspectionSummaryResponse)
@inject
async def void_inspection(
    inspection_id: UUID,
    body: VoidRequest,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> InspectionSummaryResponse:
    """Void an inspection with its reason (``gestion-formatos: manage``)."""

    return _summary_inspection(await service.void(principal, inspection_id, body.reason))


@gated.post("/inspections/{inspection_id}/files", response_model=FileResponse, status_code=201)
@inject
async def attach_file(
    inspection_id: UUID,
    request: Request,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> FileResponse:
    """Attach a support (multipart field ``file``); it is kept in the document manager."""

    upload, _ = await _upload(request, service.max_upload_bytes)
    return _file(await service.attach(principal, inspection_id, upload))


@gated.get("/inspections/{inspection_id}/files/{document_id}/link", response_model=LinkResponse)
@inject
async def file_link(
    inspection_id: UUID,
    document_id: UUID,
    inline: bool = False,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> LinkResponse:
    """A temporary link to a file of the inspection."""

    link = await service.file_link(principal, inspection_id, document_id, inline)
    return LinkResponse(url=link.url, filename=link.filename, expires_in=link.expires_in)


@gated.delete("/inspections/{inspection_id}/files/{document_id}", status_code=204)
@inject
async def detach_file(
    inspection_id: UUID,
    document_id: UUID,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> Response:
    """Remove a support of the inspection (``gestion-formatos: manage``)."""

    await service.detach(principal, inspection_id, document_id)
    return Response(status_code=204)


@gated.get("/{slug}", response_model=FormatResponse)
@inject
async def get_format(
    slug: str, principal: Principal = _principal, service: SigFormatService = _service
) -> FormatResponse:
    """A format (by slug or code) with the form of its current version."""

    fmt = await service.get_format(principal, slug)
    activity = {item.id: used for item, used in await service.list_formats(principal)}.get(
        fmt.id, FormatActivity()
    )
    current = fmt.current
    assert current is not None
    permissions = await service.format_permissions(principal, fmt)
    return FormatResponse(
        can_register=permissions.can_register,
        can_manage=permissions.can_manage,
        **_summary(fmt, activity, service.workbooks.supports(fmt.code)),
        definition=dict(current.definition.raw),
        versions=[_version(item) for item in fmt.versions],
    )


def _period(
    date_from: date | None = None,
    date_to: date | None = None,
    site: str | None = Query(default=None, max_length=150),
) -> IndicatorPeriod:
    return IndicatorPeriod(date_from=date_from, date_to=date_to, site=site or None)


_indicator_period = Depends(_period)


@gated.get("/{slug}/indicator", response_model=IndicatorResponse)
@inject
async def get_indicator(
    slug: str,
    period: IndicatorPeriod = _indicator_period,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> IndicatorResponse:
    """An indicator (P.34.F.03) out of the weighings registered; the year to date by default."""

    report = await service.indicator(principal, slug, period)
    found = report.indicator
    return IndicatorResponse(
        date_from=report.date_from,
        date_to=report.date_to,
        site=report.site,
        sources=[
            IndicatorSourceResponse(
                code=fmt.code, slug=fmt.slug, short_name=fmt.short_name, inspections=count
            )
            for fmt, count in report.sources
        ],
        totals=IndicatorFiguresResponse(**_figures(found.totals)),
        months=[
            IndicatorMonthResponse(month=month, **_figures(figures))
            for month, figures in found.months
        ],
        sites=[
            IndicatorSiteResponse(site=site, **_figures(figures)) for site, figures in found.sites
        ],
        rows=[
            IndicatorRowResponse(
                day=row.day,
                site=row.site,
                area=row.area,
                residues={key: list(names) for key, names in row.residues.items()},
                **_figures(row.figures),
            )
            for row in found.rows
        ],
        unclassified_kg=found.unclassified_kg,
    )


@gated.get("/{slug}/indicator/workbook")
@inject
async def export_indicator(
    slug: str,
    period: IndicatorPeriod = _indicator_period,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> Response:
    """The indicator on its original Excel sheet."""

    content, filename = await service.export_indicator(principal, slug, period)
    return _workbook(content, filename)


@gated.get("/{slug}/template")
@inject
async def download_template(
    slug: str,
    version: str | None = Query(default=None, max_length=10),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> Response:
    """The original, empty Excel sheet of a version (the current one by default)."""

    content, filename = await service.template(principal, slug, version)
    return _workbook(content, filename)


@gated.put("/{slug}/template", response_model=VersionResponse)
@inject
async def upload_template(
    slug: str,
    request: Request,
    version: str | None = Query(default=None, max_length=10),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> VersionResponse:
    """Keep the original sheet of a version in the document manager (multipart ``file``)."""

    upload, _ = await _upload(request, service.max_upload_bytes)
    return _version(await service.upload_template(principal, slug, version, upload))


@gated.get("/{slug}/inspections", response_model=InspectionPageResponse)
@inject
async def list_inspections(
    slug: str,
    date_from: date | None = None,
    date_to: date | None = None,
    site: str | None = Query(default=None, max_length=150),
    q: str | None = Query(default=None, max_length=100),
    source: Literal["app", "importacion"] | None = None,
    include_void: bool = False,
    only_with_findings: bool = False,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> InspectionPageResponse:
    """Inspections of a format, latest inspected first."""

    result = await service.list_inspections(
        principal,
        slug,
        _filters(date_from, date_to, site, q, source, include_void, only_with_findings),
        page,
        size,
    )
    return InspectionPageResponse(
        items=[_summary_inspection(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@gated.post("/{slug}/inspections", response_model=InspectionSummaryResponse, status_code=201)
@inject
async def register_inspection(
    slug: str,
    body: InspectionRequest,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> InspectionSummaryResponse:
    """Register an inspection with the current version (``formatos: manage``).

    The caller and the time are kept with it; it gets the next consecutive of the format.
    """

    inspection = await service.register(
        principal,
        slug,
        InspectionInput(
            inspected_on=body.inspected_on,
            header=body.header,
            sections=body.sections,
            inspector_name=body.inspector_name,
            observations=body.observations,
        ),
    )
    return _summary_inspection(inspection)


def _preview(preview: ImportPreview) -> ImportPreviewResponse:
    rows = [
        PreviewRowResponse(
            sheet=row.sheet,
            label=row.label,
            inspected_on=row.inspected_on,
            inspector_name=row.inspector_name,
            site=row.site,
            score=row.score,
            bad_count=row.bad_count,
            answered=row.answered,
            error=row.error,
        )
        for row in preview.rows
    ]
    return ImportPreviewResponse(
        rows=rows,
        issues=preview.issues,
        source_version=preview.source_version,
        version=preview.version,
        loadable=sum(1 for row in rows if row.error is None),
    )


@gated.post("/{slug}/imports/preview", response_model=ImportPreviewResponse)
@inject
async def preview_import(
    slug: str,
    request: Request,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> ImportPreviewResponse:
    """What a historical workbook holds (multipart ``file``, optional ``fallback_date``)."""

    upload, fields = await _upload(request, service.max_upload_bytes)
    return _preview(await service.preview_import(principal, slug, upload, _fallback(fields)))


@gated.post("/{slug}/imports", response_model=ImportResultResponse, status_code=201)
@inject
async def run_import(
    slug: str,
    request: Request,
    principal: Principal = _principal,
    service: SigFormatService = _service,
) -> ImportResultResponse:
    """Load the inspections of a historical workbook (``gestion-formatos: manage``)."""

    upload, fields = await _upload(request, service.max_upload_bytes)
    result = await service.run_import(principal, slug, upload, _fallback(fields))
    return ImportResultResponse(
        **_import(result.batch),
        inspections=[_summary_inspection(item) for item in result.inspections],
    )


@gated.get("/{slug}/imports", response_model=list[ImportResponse])
@inject
async def list_imports(
    slug: str, principal: Principal = _principal, service: SigFormatService = _service
) -> list[ImportResponse]:
    """The latest historical imports of a format (``gestion-formatos: manage``)."""

    return [ImportResponse(**_import(item)) for item in await service.list_imports(principal, slug)]


router.include_router(gated)

__all__ = ["router"]
