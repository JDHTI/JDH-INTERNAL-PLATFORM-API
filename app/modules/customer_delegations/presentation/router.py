"""Delegación de clientes (``/customer-delegations``, 2026-12-21).

Every endpoint needs ``read`` on ``delegacion-clientes`` (or ``comercial-director``: Comercial's
directors manage the module), except ``GET /permissions`` and ``GET /me``, which are open to
everyone signed in. Changes need ``manage``: the service decides.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, EmailStr, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.customer_delegations.application.service import (
    ClassifiedView,
    CustomerDelegationService,
    DelegationView,
)
from app.modules.customer_delegations.domain.entities import Classification
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal

MODULE = "delegacion-clientes"

router = APIRouter()
_principal = Depends(get_current_principal)
# Comercial's directors (``comercial-director`` by name) manage the module without a grant of
# its own; the service still decides every change.
_GATE = Depends(require_permission("comercial-director", MODULE))
_service = Depends(Provide[ApplicationContainer.v1_container.customer_delegation_service])

AccessLevel = Literal["all", "assigned"]


# ------------------------------------------------------------------ responses


class PermissionsResponse(BaseModel):
    can_read: bool
    can_manage: bool


class ClassificationResponse(BaseModel):
    id: UUID
    key: str
    name: str
    description: str | None
    access_level: AccessLevel
    is_active: bool
    # People with it in force today.
    user_count: int


class SellerDelegationResponse(BaseModel):
    id: UUID
    seller_code: str
    seller_name: str
    seller_team: str | None
    valid_from: date
    valid_until: date
    reason: str | None
    status: Literal["vigente", "programada", "vencida", "terminada"]
    created_by_name: str
    created_at: datetime
    ended_by_name: str | None
    ended_at: datetime | None


class UserRef(BaseModel):
    id: UUID
    name: str
    email: str
    is_active: bool


class ClassifiedUserResponse(BaseModel):
    id: UUID
    user: UserRef
    classification: ClassificationResponse
    valid_from: date
    valid_until: date | None
    status: Literal["vigente", "vencido"]
    note: str | None
    # The delegations in force today.
    active_sellers: list[SellerDelegationResponse]
    # Whether the person quotes or updates lists (``cotizador`` or ``actualizacion-listas``).
    has_quoter_access: bool
    warnings: list[Literal["sin_cotizador"]]
    created_by_name: str
    created_at: datetime


class ClassifiedUserPage(BaseModel):
    items: list[ClassifiedUserResponse]
    total: int
    page: int
    size: int


class MyClassification(BaseModel):
    key: str
    name: str
    access_level: AccessLevel


class MySeller(BaseModel):
    code: str
    name: str
    valid_from: date
    valid_until: date


class MyDelegationResponse(BaseModel):
    classification: MyClassification | None
    valid_until: date | None
    # In force or scheduled.
    sellers: list[MySeller]


class Delegate(BaseModel):
    user_name: str
    valid_until: date


class SellerOptionResponse(BaseModel):
    code: str
    name: str
    team: str | None
    coordinator_name: str | None
    # Who has the salesperson delegated (in force or scheduled).
    delegates: list[Delegate]


class SellerOptionPage(BaseModel):
    items: list[SellerOptionResponse]
    total: int
    page: int
    size: int


class DelegationEventResponse(BaseModel):
    at: datetime
    by_name: str
    action: str
    user_name: str
    detail: dict[str, Any]


class DelegationEventPage(BaseModel):
    items: list[DelegationEventResponse]
    total: int
    page: int
    size: int


# ------------------------------------------------------------------ requests


class ClassificationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=300)
    access_level: AccessLevel


class ClassificationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None
    # Refused with 409 when it differs: the level never changes.
    access_level: AccessLevel | None = None


class ClassifyRequest(BaseModel):
    email: EmailStr
    classification_id: UUID
    valid_from: date
    valid_until: date | None = None
    note: str | None = Field(default=None, max_length=300)


class ReclassifyRequest(BaseModel):
    classification_id: UUID
    valid_from: date
    valid_until: date | None = None
    note: str | None = Field(default=None, max_length=300)


class DelegateRequest(BaseModel):
    seller_codes: list[str] = Field(min_length=1, max_length=50)
    valid_from: date
    valid_until: date
    reason: str | None = Field(default=None, max_length=300)


class DelegationUpdate(BaseModel):
    valid_until: date | None = None
    reason: str | None = Field(default=None, max_length=300)


# ------------------------------------------------------------------ mapping


def _classification(item: Classification) -> ClassificationResponse:
    return ClassificationResponse(
        id=item.id,
        key=item.key,
        name=item.name,
        description=item.description,
        access_level=item.access_level,  # type: ignore[arg-type]
        is_active=item.is_active,
        user_count=item.user_count,
    )


def _delegation(view: DelegationView) -> SellerDelegationResponse:
    row = view.delegation
    return SellerDelegationResponse(
        id=row.id,
        seller_code=row.seller_code,
        seller_name=view.seller_name,
        seller_team=view.seller_team,
        valid_from=row.valid_from,
        valid_until=row.valid_until,
        reason=row.reason,
        status=view.status,  # type: ignore[arg-type]
        created_by_name=view.created_by_name,
        created_at=row.created_at,
        ended_by_name=view.ended_by_name,
        ended_at=row.ended_at,
    )


def _classified(view: ClassifiedView) -> ClassifiedUserResponse:
    item = view.classified
    return ClassifiedUserResponse(
        id=item.id,
        user=UserRef(
            id=view.user.id,
            name=view.user.display_name or view.user.email or "",
            email=view.user.email or "",
            is_active=view.user.is_active,
        ),
        classification=_classification(view.classification),
        valid_from=item.valid_from,
        valid_until=item.valid_until,
        status=view.status,  # type: ignore[arg-type]
        note=item.note,
        active_sellers=[_delegation(seller) for seller in view.active_sellers],
        has_quoter_access=view.has_quoter_access,
        warnings=list(view.warnings),  # type: ignore[arg-type]
        created_by_name=view.created_by_name,
        created_at=item.created_at,
    )


# ------------------------------------------------------------------ endpoints


@router.get("/permissions", response_model=PermissionsResponse, summary="What the caller may do")
@inject
async def permissions(
    principal: Principal = _principal, service: CustomerDelegationService = _service
) -> PermissionsResponse:
    """Si quien llama lee o gestiona la delegación de clientes; abierto, responde ``false``."""

    can_read, can_manage = await service.permissions(principal)
    return PermissionsResponse(can_read=can_read, can_manage=can_manage)


@router.get("/me", response_model=MyDelegationResponse, summary="The caller's delegation")
@inject
async def my_delegation(
    principal: Principal = _principal, service: CustomerDelegationService = _service
) -> MyDelegationResponse:
    """La clasificación vigente de quien llama y los vendedores que cubre (vigentes o
    programados)."""

    view = await service.my_delegation(principal)
    item = view.classification
    return MyDelegationResponse(
        classification=MyClassification(
            key=item.key,
            name=item.name,
            access_level=item.access_level,  # type: ignore[arg-type]
        )
        if item
        else None,
        valid_until=view.valid_until,
        sellers=[
            MySeller(
                code=seller.code,
                name=seller.name,
                valid_from=seller.valid_from,
                valid_until=seller.valid_until,
            )
            for seller in view.sellers
        ],
    )


@router.get(
    "/classifications",
    response_model=list[ClassificationResponse],
    dependencies=[_GATE],
    summary="The classifications",
)
@inject
async def classifications(
    include_inactive: bool = False,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> list[ClassificationResponse]:
    """Las clasificaciones por nombre, con sus personas vigentes."""

    return [
        _classification(item) for item in await service.classifications(principal, include_inactive)
    ]


@router.post(
    "/classifications",
    response_model=ClassificationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_GATE],
    summary="Create a classification",
)
@inject
async def create_classification(
    payload: ClassificationCreate,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> ClassificationResponse:
    """Crea una clasificación; 409 si el nombre ya existe."""

    return _classification(
        await service.create_classification(
            principal, payload.name, payload.description, payload.access_level
        )
    )


@router.patch(
    "/classifications/{classification_id}",
    response_model=ClassificationResponse,
    dependencies=[_GATE],
    summary="Change a classification",
)
@inject
async def update_classification(
    classification_id: UUID,
    payload: ClassificationUpdate,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> ClassificationResponse:
    """Renombra, describe, desactiva o reactiva; 409 si se intenta cambiar el nivel."""

    return _classification(
        await service.update_classification(
            principal,
            classification_id,
            name=payload.name,
            description=payload.description,
            description_set="description" in payload.model_fields_set,
            is_active=payload.is_active,
            access_level=payload.access_level,
        )
    )


@router.get(
    "/users",
    response_model=ClassifiedUserPage,
    dependencies=[_GATE],
    summary="The classified people",
)
@inject
async def classified_users(
    classification_id: UUID | None = None,
    q: str | None = Query(None, max_length=100),
    status_: str = Query("vigente", alias="status", pattern="^(vigente|vencido|todos)$"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> ClassifiedUserPage:
    """Las personas clasificadas; ``q`` busca por persona o por vendedor delegado."""

    result = await service.classified_users(
        principal,
        classification_id=classification_id,
        q=q,
        status=status_,
        page=page,
        size=size,
    )
    return ClassifiedUserPage(
        items=[_classified(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.post(
    "/users",
    response_model=ClassifiedUserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_GATE],
    summary="Classify a person by e-mail",
)
@inject
async def classify(
    payload: ClassifyRequest,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> ClassifiedUserResponse:
    """Clasifica a una persona por su correo; 409 si ya tiene una clasificación vigente."""

    return _classified(
        await service.classify(
            principal,
            payload.email,
            payload.classification_id,
            payload.valid_from,
            payload.valid_until,
            payload.note,
        )
    )


@router.put(
    "/users/{user_id}",
    response_model=ClassifiedUserResponse,
    dependencies=[_GATE],
    summary="Change a person's classification",
)
@inject
async def reclassify(
    user_id: UUID,
    payload: ReclassifyRequest,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> ClassifiedUserResponse:
    """Cambia la clasificación vigente de una persona; 404 si no tiene una."""

    return _classified(
        await service.reclassify(
            principal,
            user_id,
            payload.classification_id,
            payload.valid_from,
            payload.valid_until,
            payload.note,
        )
    )


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_GATE],
    summary="Remove a person's classification",
)
@inject
async def unclassify(
    user_id: UUID, principal: Principal = _principal, service: CustomerDelegationService = _service
) -> None:
    """Cierra la clasificación y termina todas sus delegaciones vigentes."""

    await service.unclassify(principal, user_id)


@router.get(
    "/users/{user_id}/delegations",
    response_model=list[SellerDelegationResponse],
    dependencies=[_GATE],
    summary="A person's delegated salespeople",
)
@inject
async def user_delegations(
    user_id: UUID,
    include_ended: bool = False,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> list[SellerDelegationResponse]:
    """Las delegaciones de una persona: vigentes y programadas, o todas con
    ``include_ended``."""

    return [
        _delegation(item)
        for item in await service.user_delegations(principal, user_id, include_ended)
    ]


@router.post(
    "/users/{user_id}/delegations",
    response_model=list[SellerDelegationResponse],
    status_code=status.HTTP_201_CREATED,
    dependencies=[_GATE],
    summary="Delegate salespeople to a person",
)
@inject
async def delegate(
    user_id: UUID,
    payload: DelegateRequest,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> list[SellerDelegationResponse]:
    """Asigna vendedores a una persona clasificada, con fecha de inicio y de fin."""

    return [
        _delegation(item)
        for item in await service.delegate(
            principal,
            user_id,
            payload.seller_codes,
            payload.valid_from,
            payload.valid_until,
            payload.reason,
        )
    ]


@router.patch(
    "/delegations/{delegation_id}",
    response_model=SellerDelegationResponse,
    dependencies=[_GATE],
    summary="Extend or shorten a delegation",
)
@inject
async def change_delegation(
    delegation_id: UUID,
    payload: DelegationUpdate,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> SellerDelegationResponse:
    """Extiende o acorta la delegación, o cambia su motivo."""

    return _delegation(
        await service.change_delegation(
            principal,
            delegation_id,
            valid_until=payload.valid_until,
            reason=payload.reason,
            reason_set="reason" in payload.model_fields_set,
        )
    )


@router.delete(
    "/delegations/{delegation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_GATE],
    summary="End a delegation now",
)
@inject
async def end_delegation(
    delegation_id: UUID,
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> None:
    """Termina la delegación hoy."""

    await service.end_delegation(principal, delegation_id)


@router.get(
    "/sellers",
    response_model=SellerOptionPage,
    dependencies=[_GATE],
    summary="Active salespeople to delegate",
)
@inject
async def sellers(
    q: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> SellerOptionPage:
    """Vendedores activos por código, nombre o equipo, con quién los tiene delegados."""

    result = await service.sellers(principal, q, page, size)
    return SellerOptionPage(
        items=[
            SellerOptionResponse(
                code=item.code,
                name=item.name,
                team=item.team,
                coordinator_name=item.coordinator_name,
                delegates=[
                    Delegate(user_name=name, valid_until=until) for name, until in item.delegates
                ],
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.get(
    "/history",
    response_model=DelegationEventPage,
    dependencies=[_GATE],
    summary="The module's log",
)
@inject
async def history(
    user_id: UUID | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    principal: Principal = _principal,
    service: CustomerDelegationService = _service,
) -> DelegationEventPage:
    """La bitácora de clasificaciones y delegaciones, la más reciente primero."""

    result = await service.history(principal, user_id, page, size)
    return DelegationEventPage(
        items=[
            DelegationEventResponse(
                at=item.at,
                by_name=item.by_name,
                action=item.action,
                user_name=item.user_name,
                detail=item.detail,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        size=result.size,
    )
