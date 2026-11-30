"""HTTP endpoints of the training routes.

``router`` is mounted under ``/training``: what the signed-in person follows (session only).
``area_router`` is mounted under ``/areas``: the owner area's management, at
``/areas/{slug}/training``. Its ``GET /permissions`` answers ``false`` instead of 403; every
other endpoint needs ``read`` on ``rutas-formacion`` and the service checks the area.
``admin_router`` is mounted under ``/training``: the same endpoints at ``/training/admin`` for
the general manager (``gestion-formacion``), over every area's routes.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission

# The page of ``/documents/search``, so a step's document picker reads the same shape.
from app.modules.documents.presentation.router import DocumentPageResponse, DocumentResponse
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.training.application.dto import (
    AssigneeView,
    MyTraining,
    QuizCommand,
    ReportPerson,
    RouteAdminView,
    RouteCommand,
    RouteProgress,
    RouteReport,
    SectionCommand,
    StepCommand,
    StepDetail,
)
from app.modules.training.application.learning import TrainingLearnerService
from app.modules.training.application.management import (
    ADMIN_MODULE,
    MODULE,
    TrainingManagementService,
)
from app.modules.training.domain.entities import (
    DESCRIPTION_MAX,
    ENLACE,
    MAX_OPTIONS,
    MAX_QUESTIONS,
    MIN_OPTIONS,
    SIG,
    TITLE_MAX,
    URL_MAX,
    Attempt,
    QuizQuestion,
    StepProgress,
)

router = APIRouter()
area_router = APIRouter()
admin_router = APIRouter()

_principal = Depends(get_current_principal)
_learner = Depends(Provide[ApplicationContainer.v1_container.training_learner_service])


# --- Learner schemas ---


class AreaRefResponse(BaseModel):
    slug: str
    name: str


class StepSummaryResponse(BaseModel):
    id: UUID
    kind: str
    title: str
    description: str | None
    status: str
    has_quiz: bool
    passing_score: int | None
    attended_at: datetime | None
    completed_at: datetime | None
    best_score: int | None


class SectionProgressResponse(BaseModel):
    id: UUID
    title: str
    steps: list[StepSummaryResponse]


class RouteProgressResponse(BaseModel):
    id: UUID
    slug: str
    title: str
    description: str | None
    owner_area: AreaRefResponse | None
    locked: bool
    assigned_directly: bool
    total_steps: int
    completed_steps: int
    sections: list[SectionProgressResponse]


class MyTrainingResponse(BaseModel):
    preview: bool
    general: RouteProgressResponse | None
    routes: list[RouteProgressResponse]


class RouteRefResponse(BaseModel):
    id: UUID
    slug: str
    title: str


class SectionRefResponse(BaseModel):
    id: UUID
    title: str


class StepDocumentResponse(BaseModel):
    id: UUID
    name: str
    extension: str
    size_bytes: int


class LearnerQuestionResponse(BaseModel):
    """Without ``correct_index``: the correct answer never leaves the API."""

    id: UUID
    text: str
    options: list[str]


class AttemptResponse(BaseModel):
    id: UUID
    score: int
    passed: bool
    correct_count: int
    total: int
    created_at: datetime


class StepDetailResponse(StepSummaryResponse):
    route: RouteRefResponse
    section: SectionRefResponse
    document: StepDocumentResponse | None
    url: str | None
    sig_modulo: str | None
    questions: list[LearnerQuestionResponse]
    attempts: list[AttemptResponse]
    previous_step_id: UUID | None
    next_step_id: UUID | None


class AttemptRequest(BaseModel):
    answers: list[int] = Field(max_length=MAX_QUESTIONS)


class DownloadLinkResponse(BaseModel):
    url: str
    filename: str
    expires_in: int


def _summary(p: StepProgress) -> StepSummaryResponse:
    return StepSummaryResponse(
        id=p.step.id,
        kind=p.step.kind,
        title=p.step.title,
        description=p.step.description,
        status=p.status,
        has_quiz=p.step.has_quiz,
        passing_score=p.step.passing_score if p.step.has_quiz else None,
        attended_at=p.attended_at,
        completed_at=p.completed_at,
        best_score=p.best_score,
    )


def _route_progress(route: RouteProgress) -> RouteProgressResponse:
    owner = route.owner_area
    return RouteProgressResponse(
        id=route.route.id,
        slug=route.route.slug,
        title=route.route.title,
        description=route.route.description,
        owner_area=AreaRefResponse(slug=owner.slug, name=owner.name) if owner else None,
        locked=route.locked,
        assigned_directly=route.assigned_directly,
        total_steps=route.total_steps,
        completed_steps=route.completed_steps,
        sections=[
            SectionProgressResponse(
                id=section.id, title=section.title, steps=[_summary(p) for p in steps]
            )
            for section, steps in route.sections()
        ],
    )


def _attempt(attempt: Attempt) -> AttemptResponse:
    return AttemptResponse(
        id=attempt.id,
        score=attempt.score,
        passed=attempt.passed,
        correct_count=attempt.correct_count,
        total=attempt.total,
        created_at=attempt.created_at,
    )


def _step_detail(detail: StepDetail) -> StepDetailResponse:
    step = detail.progress.step
    document = detail.document
    return StepDetailResponse(
        **_summary(detail.progress).model_dump(),
        route=RouteRefResponse(
            id=detail.route.id, slug=detail.route.slug, title=detail.route.title
        ),
        section=SectionRefResponse(
            id=detail.progress.section.id, title=detail.progress.section.title
        ),
        document=(
            StepDocumentResponse(
                id=document.id,
                name=document.name,
                extension=document.extension,
                size_bytes=document.size_bytes,
            )
            if document
            else None
        ),
        url=step.url if step.kind == ENLACE else None,
        sig_modulo=step.sig_modulo if step.kind == SIG else None,
        questions=[
            LearnerQuestionResponse(id=q.id, text=q.text, options=q.options)
            for q in detail.questions
        ],
        attempts=[_attempt(a) for a in detail.attempts],
        previous_step_id=detail.previous_step_id,
        next_step_id=detail.next_step_id,
    )


def _my_training(training: MyTraining) -> MyTrainingResponse:
    return MyTrainingResponse(
        preview=training.preview,
        general=_route_progress(training.general) if training.general else None,
        routes=[_route_progress(r) for r in training.routes],
    )


# --- Learner endpoints ---


@router.get("/me", response_model=MyTrainingResponse, summary="My training routes")
@inject
async def my_training(
    principal: Principal = _principal, service: TrainingLearnerService = _learner
) -> MyTrainingResponse:
    return _my_training(await service.my_training(principal))


@router.get("/steps/{step_id}", response_model=StepDetailResponse, summary="One step of my routes")
@inject
async def get_step(
    step_id: UUID, principal: Principal = _principal, service: TrainingLearnerService = _learner
) -> StepDetailResponse:
    return _step_detail(await service.step(step_id, principal))


@router.post(
    "/steps/{step_id}/attendance",
    response_model=StepSummaryResponse,
    summary="Confirm attendance",
    description="Idempotent: the first `attended_at` is kept.",
)
@inject
async def confirm_attendance(
    step_id: UUID, principal: Principal = _principal, service: TrainingLearnerService = _learner
) -> StepSummaryResponse:
    return _summary(await service.confirm_attendance(step_id, principal))


@router.post(
    "/steps/{step_id}/attempts",
    response_model=AttemptResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a quiz attempt",
    description="One option index per question, in question order. The API grades it.",
)
@inject
async def submit_attempt(
    step_id: UUID,
    payload: AttemptRequest,
    principal: Principal = _principal,
    service: TrainingLearnerService = _learner,
) -> AttemptResponse:
    return _attempt(await service.submit_attempt(step_id, payload.answers, principal))


@router.get(
    "/steps/{step_id}/download-url",
    response_model=DownloadLinkResponse,
    summary="Download link of the step's document",
    description="The step must be assigned and unlocked; the `documentos` permission is skipped.",
)
@inject
async def step_download_url(
    step_id: UUID, principal: Principal = _principal, service: TrainingLearnerService = _learner
) -> DownloadLinkResponse:
    link = await service.download_link(step_id, principal)
    return DownloadLinkResponse(url=link.url, filename=link.filename, expires_in=link.expires_in)


# --- Management schemas ---


class PermissionsResponse(BaseModel):
    can_read: bool
    can_manage: bool


class RoleOptionResponse(BaseModel):
    id: UUID
    name: str


class AreaOptionResponse(BaseModel):
    slug: str
    name: str
    roles: list[RoleOptionResponse]


class OptionsResponse(BaseModel):
    areas: list[AreaOptionResponse]


class RouteAdminResponse(BaseModel):
    id: UUID
    slug: str
    title: str
    description: str | None
    published: bool
    owner_area: AreaRefResponse | None
    audience: list[AreaRefResponse]
    section_count: int
    step_count: int
    assignee_count: int
    updated_at: datetime


class AssigneeResponse(BaseModel):
    user_id: UUID
    name: str
    email: str | None
    assigned_by: str
    assigned_at: datetime


class AssignRequest(BaseModel):
    user_ids: list[UUID] = Field(min_length=1, max_length=200)


class PersonOptionResponse(BaseModel):
    id: UUID
    display_name: str | None
    email: str | None


class SectionRoleResponse(BaseModel):
    id: UUID
    name: str
    area_slug: str
    area_name: str


class AdminDocumentResponse(BaseModel):
    id: UUID
    name: str
    extension: str


class AdminQuestionResponse(BaseModel):
    id: UUID
    text: str
    options: list[str]
    correct_index: int


class AdminStepResponse(BaseModel):
    id: UUID
    position: int
    kind: str
    title: str
    description: str | None
    document: AdminDocumentResponse | None
    url: str | None
    passing_score: int | None
    questions: list[AdminQuestionResponse]
    attendance_count: int


class AdminSectionResponse(BaseModel):
    id: UUID
    title: str
    position: int
    for_everyone: bool
    roles: list[SectionRoleResponse]
    steps: list[AdminStepResponse]


class RouteAdminDetailResponse(RouteAdminResponse):
    sections: list[AdminSectionResponse]


class RouteCreateRequest(BaseModel):
    # Only the general manager names it; the area endpoints use the area of the path.
    owner_area_slug: str | None = Field(default=None, max_length=50)
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    audience_area_slugs: list[str] = Field(default_factory=list)


class RouteUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    audience_area_slugs: list[str] | None = None
    published: bool | None = None


class SectionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    for_everyone: bool = False
    role_ids: list[UUID] = Field(default_factory=list)


class SectionUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    for_everyone: bool | None = None
    role_ids: list[UUID] | None = None


class OrderRequest(BaseModel):
    ids: list[UUID]


class StepRequest(BaseModel):
    kind: Literal["documento", "enlace"]
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    document_id: UUID | None = None
    url: str | None = Field(default=None, max_length=URL_MAX)


class StepUpdateRequest(BaseModel):
    kind: Literal["documento", "enlace"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    document_id: UUID | None = None
    url: str | None = Field(default=None, max_length=URL_MAX)


class QuestionRequest(BaseModel):
    text: str = Field(min_length=1)
    options: list[str] = Field(min_length=MIN_OPTIONS, max_length=MAX_OPTIONS)
    correct_index: int = Field(ge=0)


class QuizRequest(BaseModel):
    passing_score: int | None = Field(default=None, ge=0, le=100)
    questions: list[QuestionRequest] = Field(default_factory=list, max_length=MAX_QUESTIONS)


class ReportStepResponse(BaseModel):
    id: UUID
    title: str
    section_title: str
    has_quiz: bool


class ReportCellResponse(BaseModel):
    step_id: UUID
    assigned: bool
    attended_at: datetime | None
    best_score: int | None
    passed: bool
    attempts: int


class ReportPersonResponse(BaseModel):
    user_id: UUID
    name: str
    email: str | None
    area_name: str
    role_name: str | None
    hire_date: date | None
    completed_steps: int
    total_steps: int
    assigned_directly: bool
    cells: list[ReportCellResponse]


class RouteReportResponse(BaseModel):
    steps: list[ReportStepResponse]
    people: list[ReportPersonResponse]


def _route_admin(view: RouteAdminView) -> dict:
    route = view.route
    return {
        "id": route.id,
        "slug": route.slug,
        "title": route.title,
        "description": route.description,
        "published": route.published,
        "owner_area": (
            AreaRefResponse(slug=view.owner_area.slug, name=view.owner_area.name)
            if view.owner_area
            else None
        ),
        "audience": [AreaRefResponse(slug=a.slug, name=a.name) for a in view.audience],
        "section_count": view.section_count,
        "step_count": view.step_count,
        "assignee_count": view.assignee_count,
        "updated_at": route.updated_at,
    }


def _route_detail(view: RouteAdminView) -> RouteAdminDetailResponse:
    sections = []
    for section in view.route.sections:
        roles = [
            SectionRoleResponse(
                id=r.role.id, name=r.role.name, area_slug=r.area.slug, area_name=r.area.name
            )
            for r in sorted(
                (view.roles[i] for i in section.role_ids if i in view.roles),
                key=lambda r: (r.area.name, r.role.name),
            )
        ]
        steps = []
        for step in section.steps:
            document = view.documents.get(step.document_id) if step.document_id else None
            steps.append(
                AdminStepResponse(
                    id=step.id,
                    position=step.position,
                    kind=step.kind,
                    title=step.title,
                    description=step.description,
                    document=(
                        AdminDocumentResponse(
                            id=document.id, name=document.name, extension=document.extension
                        )
                        if document
                        else None
                    ),
                    url=step.url,
                    passing_score=step.passing_score,
                    questions=[
                        AdminQuestionResponse(
                            id=q.id, text=q.text, options=q.options, correct_index=q.correct_index
                        )
                        for q in step.questions
                    ],
                    attendance_count=view.attendance.get(step.id, 0),
                )
            )
        sections.append(
            AdminSectionResponse(
                id=section.id,
                title=section.title,
                position=section.position,
                for_everyone=section.for_everyone,
                roles=roles,
                steps=steps,
            )
        )
    return RouteAdminDetailResponse(**_route_admin(view), sections=sections)


def _report(report: RouteReport) -> RouteReportResponse:
    return RouteReportResponse(
        steps=[
            ReportStepResponse(
                id=s.id, title=s.title, section_title=s.section_title, has_quiz=s.has_quiz
            )
            for s in report.steps
        ],
        people=[
            ReportPersonResponse(
                user_id=p.user_id,
                name=p.name,
                email=p.email,
                area_name=p.area_name,
                role_name=p.role_name,
                hire_date=p.hire_date,
                completed_steps=p.completed_steps,
                total_steps=p.total_steps,
                assigned_directly=p.assigned_directly,
                cells=[
                    ReportCellResponse(
                        step_id=c.step_id,
                        assigned=c.assigned,
                        attended_at=c.attended_at,
                        best_score=c.best_score,
                        passed=c.passed,
                        attempts=len(c.attempts),
                    )
                    for c in p.cells
                ],
            )
            for p in report.people
        ],
    )


_CSV_HEADER = (
    "Nombre",
    "Correo",
    "Área",
    "Rol",
    "Asignación",
    "Fecha de ingreso",
    "Tramo",
    "Paso",
    "Asistencia",
    "Intento",
    "Fecha del intento",
    "Puntaje",
    "Correctas",
    "Preguntas",
    "Aprobado",
)


def _safe_cell(value: object) -> str:
    """Text of a cell, with spreadsheet formulas neutralized."""

    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def _assignment(person: ReportPerson) -> str:
    """How the person has the route: by area, directly, or both."""

    if person.in_audience and person.assigned_directly:
        return "área y directa"
    return "directa" if person.assigned_directly else "área"


def _report_csv(report: RouteReport) -> str:
    """One row per assigned step and attempt; a step without attempts has one row."""

    titles = {s.id: (s.section_title, s.title) for s in report.steps}
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(_CSV_HEADER)
    for person in report.people:
        base = [
            person.name,
            person.email,
            person.area_name,
            person.role_name,
            _assignment(person),
            person.hire_date.isoformat() if person.hire_date else "",
        ]
        for cell in person.cells:
            if not cell.assigned:
                continue
            section_title, step_title = titles[cell.step_id]
            attended = cell.attended_at.isoformat() if cell.attended_at else ""
            head = [*base, section_title, step_title, attended]
            if not cell.attempts:
                writer.writerow([_safe_cell(v) for v in [*head, "", "", "", "", "", ""]])
            for number, attempt in enumerate(cell.attempts, start=1):
                row = [
                    *head,
                    number,
                    attempt.created_at.isoformat(),
                    attempt.score,
                    attempt.correct_count,
                    attempt.total,
                    "Sí" if attempt.passed else "No",
                ]
                writer.writerow([_safe_cell(v) for v in row])
    return "﻿" + buffer.getvalue()


def _route_command(payload: BaseModel) -> RouteCommand:
    return RouteCommand(fields=frozenset(payload.model_fields_set), **payload.model_dump())


def _section_command(payload: BaseModel) -> SectionCommand:
    return SectionCommand(fields=frozenset(payload.model_fields_set), **payload.model_dump())


def _step_command(payload: BaseModel) -> StepCommand:
    return StepCommand(fields=frozenset(payload.model_fields_set), **payload.model_dump())


# --- Management endpoints ---
#
# One set of endpoints in two scopes: the owner area (``/areas/{slug}/training``, gated by
# ``rutas-formacion``) and the general manager (``/training/admin``, gated by
# ``gestion-formacion``). The service is resolved from the request's container instead of
# ``Provide``: these endpoints are built by a factory, and a closure is not wired.


def _management(request: Request) -> TrainingManagementService:
    return request.app.state.container.v1_container.training_management_service()


def _assignee(view: AssigneeView) -> AssigneeResponse:
    return AssigneeResponse(
        user_id=view.user_id,
        name=view.name,
        email=view.email,
        assigned_by=view.assigned_by,
        assigned_at=view.assigned_at,
    )


def _document(document) -> DocumentResponse:
    return DocumentResponse.model_validate(document, from_attributes=True)


def _management_router(prefix: str, scope, gate) -> APIRouter:
    """The management endpoints under ``prefix``.

    Args:
        prefix (str): ``/{slug}/training`` for the owner area, ``/admin`` for the manager.
        scope: Dependency that gives the area slug, or ``None`` for every area.
        gate: Read gate of the scope's module.

    Returns:
        APIRouter: The endpoints.
    """

    api = APIRouter()
    _scope = Depends(scope)
    _gated = Depends(gate)
    _service = Depends(_management)

    @api.get(
        f"{prefix}/permissions",
        response_model=PermissionsResponse,
        summary="What the caller may do with the training routes",
    )
    async def training_permissions(
        slug: str | None = _scope,
        principal: Principal = _principal,
        service: TrainingManagementService = _service,
    ) -> PermissionsResponse:
        can_read, can_manage = await service.permissions(slug, principal)
        return PermissionsResponse(can_read=can_read, can_manage=can_manage)

    @api.get(
        f"{prefix}/options",
        response_model=OptionsResponse,
        summary="Every area with its roles, for the audience and section pickers",
    )
    async def training_options(
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> OptionsResponse:
        return OptionsResponse(
            areas=[
                AreaOptionResponse(
                    slug=o.area.slug,
                    name=o.area.name,
                    roles=[RoleOptionResponse(id=r.id, name=r.name) for r in o.roles],
                )
                for o in await service.options(slug, principal)
            ]
        )

    @api.get(f"{prefix}/routes", response_model=list[RouteAdminResponse], summary="Routes")
    async def list_routes(
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> list[RouteAdminResponse]:
        return [
            RouteAdminResponse(**_route_admin(v))
            for v in await service.list_routes(slug, principal)
        ]

    @api.post(
        f"{prefix}/routes",
        response_model=RouteAdminDetailResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Create route",
        description=(
            "Unpublished; the owner area joins the audience. The general manager names the "
            "owner in `owner_area_slug`."
        ),
    )
    async def create_route(
        payload: RouteCreateRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.create_route(slug, _route_command(payload), principal))

    @api.get(
        f"{prefix}/routes/{{route_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Route detail",
    )
    async def get_route(
        route_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.get_route(slug, route_id, principal))

    @api.patch(
        f"{prefix}/routes/{{route_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Update route",
    )
    async def update_route(
        route_id: UUID,
        payload: RouteUpdateRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        view = await service.update_route(slug, route_id, _route_command(payload), principal)
        return _route_detail(view)

    @api.delete(
        f"{prefix}/routes/{{route_id}}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary="Delete route",
        description="409 when someone already confirmed attendance: unpublish it instead.",
    )
    async def delete_route(
        route_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> None:
        await service.delete_route(slug, route_id, principal)

    @api.post(
        f"{prefix}/routes/{{route_id}}/sections",
        response_model=RouteAdminDetailResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add section",
    )
    async def add_section(
        route_id: UUID,
        payload: SectionRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        view = await service.add_section(slug, route_id, _section_command(payload), principal)
        return _route_detail(view)

    @api.put(
        f"{prefix}/routes/{{route_id}}/sections/order",
        response_model=RouteAdminDetailResponse,
        summary="Reorder sections",
    )
    async def order_sections(
        route_id: UUID,
        payload: OrderRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.order_sections(slug, route_id, payload.ids, principal))

    @api.patch(
        f"{prefix}/sections/{{section_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Update section",
    )
    async def update_section(
        section_id: UUID,
        payload: SectionUpdateRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        view = await service.update_section(slug, section_id, _section_command(payload), principal)
        return _route_detail(view)

    @api.delete(
        f"{prefix}/sections/{{section_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Delete section",
        description="409 when one of its steps has attendance.",
    )
    async def delete_section(
        section_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.delete_section(slug, section_id, principal))

    @api.post(
        f"{prefix}/sections/{{section_id}}/steps",
        response_model=RouteAdminDetailResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Add step",
    )
    async def add_step(
        section_id: UUID,
        payload: StepRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        view = await service.add_step(slug, section_id, _step_command(payload), principal)
        return _route_detail(view)

    @api.put(
        f"{prefix}/sections/{{section_id}}/steps/order",
        response_model=RouteAdminDetailResponse,
        summary="Reorder steps",
    )
    async def order_steps(
        section_id: UUID,
        payload: OrderRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.order_steps(slug, section_id, payload.ids, principal))

    @api.patch(
        f"{prefix}/steps/{{step_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Update step",
    )
    async def update_step(
        step_id: UUID,
        payload: StepUpdateRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        view = await service.update_step(slug, step_id, _step_command(payload), principal)
        return _route_detail(view)

    @api.delete(
        f"{prefix}/steps/{{step_id}}",
        response_model=RouteAdminDetailResponse,
        summary="Delete step",
        description="409 when it has attendance.",
    )
    async def delete_step(
        step_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        return _route_detail(await service.delete_step(slug, step_id, principal))

    @api.put(
        f"{prefix}/steps/{{step_id}}/quiz",
        response_model=RouteAdminDetailResponse,
        summary="Replace the step's quiz",
        description="Replaces the whole quiz; `null` with `[]` removes it. Earlier attempts stay.",
    )
    async def replace_quiz(
        step_id: UUID,
        payload: QuizRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> RouteAdminDetailResponse:
        command = QuizCommand(
            passing_score=payload.passing_score,
            questions=[
                QuizQuestion(text=q.text, options=list(q.options), correct_index=q.correct_index)
                for q in payload.questions
            ],
        )
        return _route_detail(await service.replace_quiz(slug, step_id, command, principal))

    @api.get(
        f"{prefix}/routes/{{route_id}}/report",
        response_model=RouteReportResponse,
        summary="Attendance and evaluation report",
        description="`?format=csv` downloads every attempt as `text/csv` (`;`, UTF-8 with BOM).",
        responses={200: {"content": {"text/csv": {}}}},
    )
    async def route_report(
        route_id: UUID,
        format_: Literal["json", "csv"] = Query(default="json", alias="format"),
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ):
        report = await service.report(slug, route_id, principal)
        if format_ == "json":
            return _report(report)
        filename = f"formacion-{report.route.slug}-{date.today().isoformat()}.csv"
        return Response(
            content=_report_csv(report),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "no-store",
            },
        )

    @api.get(
        f"{prefix}/routes/{{route_id}}/assignees",
        response_model=list[AssigneeResponse],
        summary="People the route is assigned to directly",
    )
    async def list_assignees(
        route_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> list[AssigneeResponse]:
        return [_assignee(v) for v in await service.assignees(slug, route_id, principal)]

    @api.post(
        f"{prefix}/routes/{{route_id}}/assignees",
        response_model=list[AssigneeResponse],
        status_code=status.HTTP_201_CREATED,
        summary="Assign the route to people",
        description=(
            "They see every section, whatever their area. Someone already assigned is not an "
            "error. Returns every assignee."
        ),
    )
    async def assign_route(
        route_id: UUID,
        payload: AssignRequest,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> list[AssigneeResponse]:
        views = await service.assign(slug, route_id, payload.user_ids, principal)
        return [_assignee(v) for v in views]

    @api.delete(
        f"{prefix}/routes/{{route_id}}/assignees/{{user_id}}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary="Remove a direct assignment",
        description="The person's attendance and attempts stay.",
    )
    async def unassign_route(
        route_id: UUID,
        user_id: UUID,
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> None:
        await service.unassign(slug, route_id, user_id, principal)

    @api.get(
        f"{prefix}/people",
        response_model=list[PersonOptionResponse],
        summary="Active platform users for the assignment picker",
        description="Name or email containing `q`; at most 20. A blank `q` finds nobody.",
    )
    async def search_people(
        q: str | None = Query(default=None, max_length=100),
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> list[PersonOptionResponse]:
        return [
            PersonOptionResponse(id=p.id, display_name=p.display_name, email=p.email)
            for p in await service.search_people(slug, q, principal)
        ]

    @api.get(
        f"{prefix}/routes/{{route_id}}/documents",
        response_model=DocumentPageResponse,
        summary="Documents of the route's owner area, for a step's document picker",
        description=(
            "Same page as `/documents/search`, limited to the owner area of the route. The "
            "`documentos` permission is not needed; `manage` on the training routes is."
        ),
    )
    async def route_documents(
        route_id: UUID,
        q: str | None = Query(default=None, max_length=200),
        page: int = Query(default=1, ge=1),
        size: int = Query(default=20, ge=1, le=100),
        slug: str | None = _scope,
        principal: Principal = _gated,
        service: TrainingManagementService = _service,
    ) -> DocumentPageResponse:
        found = await service.route_documents(slug, route_id, q, page, size, principal)
        return DocumentPageResponse(
            items=[_document(d) for d in found.items],
            total=found.total,
            page=found.page,
            size=found.size,
            pages=found.pages,
        )

    return api


async def _owner_area(slug: str) -> str:
    return slug


async def _every_area() -> None:
    return None


area_router.include_router(
    _management_router("/{slug}/training", _owner_area, require_permission(MODULE))
)
admin_router.include_router(
    _management_router("/admin", _every_area, require_permission(ADMIN_MODULE))
)


__all__ = ["admin_router", "area_router", "router"]
