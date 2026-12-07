"""Endpoints of Actualización de maestros (``/masters-refresh``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.masters_refresh.application.service import (
    MasterCard,
    MasterRefreshService,
    Overview,
)
from app.modules.masters_refresh.domain.entities import (
    MASTERS_BY_KEY,
    MODULE,
    MasterRefresh,
    SequenceStatus,
)

router = APIRouter()
_GATE = Depends(require_permission(MODULE))
_service = Depends(Provide[ApplicationContainer.v1_container.masters_refresh_service])
_principal = Depends(get_current_principal)

RefreshState = Literal["esperando", "en_cola", "corriendo", "exitosa", "fallida"]
DwhStateName = Literal["inactiva", "en_cola", "corriendo", "exitosa", "fallida"]


class PermissionsResponse(BaseModel):
    can_read: bool
    can_manage: bool


class RefreshResponse(BaseModel):
    """A refresh someone asked for. ``esperando``: not launched yet, it waits for another
    master (Productos for Clientes); ``en_cola``: launched, the DWH has it waiting behind
    another sequence of its own."""

    id: UUID
    master: str
    master_label: str
    status: RefreshState
    requested_by: str
    requested_at: datetime
    launched_at: datetime | None
    # The DWH was already running it when asked: the refresh followed that run.
    joined: bool
    started_at: datetime | None
    # When the fresh data became visible in consumo.
    data_ready_at: datetime | None
    finished_at: datetime | None
    duration_s: int | None
    error: str | None
    # The platform's copies queued after a success (app jobs).
    follow_up_jobs: list[str]


class DwhSequenceResponse(BaseModel):
    """The DWH sequence as dwh-api reports it (its last run, or the one in course)."""

    estado: DwhStateName
    fase: str | None
    detalle: str | None
    corrida_id: str | None
    solicitada_at: datetime | None
    inicio: datetime | None
    datos_listos: datetime | None
    fin: datetime | None
    duracion_s: int | None
    codigo_salida: int | None
    ultima_actualizacion_exitosa: datetime | None
    duracion_tipica_s: int | None


class MasterCardResponse(BaseModel):
    key: str
    label: str
    description: str
    sequence: str
    typical_minutes: int
    # The refresh in course (esperando, en_cola or corriendo), if any.
    current: RefreshResponse | None
    last: RefreshResponse | None
    last_success: RefreshResponse | None
    dwh: DwhSequenceResponse | None
    # Why ``dwh`` is missing (not configured, unreachable, sequence not offered yet).
    dwh_error: str | None
    # The master it waits for while that one is in course: launching it now queues it.
    waits_for: str | None


class OverviewResponse(BaseModel):
    # Whether the API has dwh-api's URL.
    configured: bool
    # Whether the background loop that follows the refreshes runs (MASTERS_REFRESH_ENABLED).
    enabled: bool
    # Set when a launch now would wait behind a scheduled DWH load (a warning, not a block).
    warning: str | None
    masters: list[MasterCardResponse]
    history: list[RefreshResponse]


class RunRequest(BaseModel):
    masters: list[Literal["clientes", "productos"]] = Field(min_length=1, max_length=2)


class OutcomeResponse(BaseModel):
    master: str
    refresh: RefreshResponse | None
    # Information, not an error: "Ya hay una actualización en curso", "Se lanzará cuando
    # termine Clientes", or why it could not be launched.
    message: str | None


class RunResponse(BaseModel):
    outcomes: list[OutcomeResponse]
    warning: str | None


def _refresh(item: MasterRefresh | None) -> RefreshResponse | None:
    if item is None:
        return None
    master = MASTERS_BY_KEY.get(item.master)
    return RefreshResponse(
        id=item.id,
        master=item.master,
        master_label=master.label if master else item.master,
        status=item.status.value,
        requested_by=item.requested_by,
        requested_at=item.requested_at,
        launched_at=item.launched_at,
        joined=item.joined,
        started_at=item.started_at,
        data_ready_at=item.data_ready_at,
        finished_at=item.finished_at,
        duration_s=item.duration_s,
        error=item.error,
        follow_up_jobs=list(item.follow_up_jobs),
    )


def _dwh(state: SequenceStatus | None) -> DwhSequenceResponse | None:
    if state is None:
        return None
    return DwhSequenceResponse(
        estado=state.estado.value,
        fase=state.fase,
        detalle=state.detalle,
        corrida_id=state.corrida_id,
        solicitada_at=state.solicitada_at,
        inicio=state.inicio,
        datos_listos=state.datos_listos,
        fin=state.fin,
        duracion_s=state.duracion_s,
        codigo_salida=state.codigo_salida,
        ultima_actualizacion_exitosa=state.ultima_actualizacion_exitosa,
        duracion_tipica_s=state.duracion_tipica_s,
    )


def _card(card: MasterCard) -> MasterCardResponse:
    return MasterCardResponse(
        key=card.master.key,
        label=card.master.label,
        description=card.master.description,
        sequence=card.master.sequence,
        typical_minutes=card.master.typical_minutes,
        current=_refresh(card.current),
        last=_refresh(card.last),
        last_success=_refresh(card.last_success),
        dwh=_dwh(card.dwh),
        dwh_error=card.dwh_error,
        waits_for=card.waits_for,
    )


def _overview(result: Overview) -> OverviewResponse:
    return OverviewResponse(
        configured=result.configured,
        enabled=result.enabled,
        warning=result.warning,
        masters=[_card(card) for card in result.masters],
        history=[item for item in map(_refresh, result.history) if item is not None],
    )


@router.get("/permissions", response_model=PermissionsResponse, summary="What the caller may do")
@inject
async def permissions(
    principal: Principal = _principal, service: MasterRefreshService = _service
) -> PermissionsResponse:
    """Open to everyone: ``false`` when the caller has no access (no 403)."""

    can_read, can_manage = await service.permissions(principal)
    return PermissionsResponse(can_read=can_read, can_manage=can_manage)


@router.get(
    "",
    response_model=OverviewResponse,
    dependencies=[_GATE],
    summary="The panel: each master's refresh, its last ones and the DWH's state",
)
@inject
async def overview(
    history: int = Query(default=20, ge=1, le=100),
    principal: Principal = _principal,
    service: MasterRefreshService = _service,
) -> OverviewResponse:
    """``read``. The DWH is asked live; a card carries ``dwh_error`` when it cannot be."""

    return _overview(await service.overview(principal, history))


@router.post(
    "/run",
    response_model=RunResponse,
    status_code=202,
    dependencies=[_GATE],
    summary="Refresh these masters in the DWH (in the background)",
)
@inject
async def run(
    body: RunRequest, principal: Principal = _principal, service: MasterRefreshService = _service
) -> RunResponse:
    """``manage``. Clientes goes before Productos; Productos asked while Clientes is in course
    waits and is launched when Clientes ends. A master already in course is not launched again
    (its outcome says so). Whoever asks gets a notice when each one ends. 409 when the loop is
    off; 503 when the DWH link is not configured or the DWH cannot be reached."""

    result = await service.request(principal, body.masters)
    return RunResponse(
        outcomes=[
            OutcomeResponse(
                master=item.master, refresh=_refresh(item.refresh), message=item.message
            )
            for item in result.outcomes
        ],
        warning=result.warning,
    )


__all__ = ["router"]
