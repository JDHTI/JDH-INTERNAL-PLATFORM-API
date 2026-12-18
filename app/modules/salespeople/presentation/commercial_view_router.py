"""Vista comercial endpoints (``/commercial-view``, 2026-12-18).

BI and the platform administrators act as a salesperson, a coordinator or a director of the
commercial master. These endpoints always work as the real person (``get_real_principal``):
starting the view sets the ``internal_platform_view`` cookie, which makes every other request
act as the viewed person; leaving it clears the cookie.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.core.config import get_settings
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import VIEW_COOKIE_NAME, get_real_principal
from app.modules.salespeople.application.commercial_view import (
    KIND_LABELS,
    ActiveView,
    CommercialViewService,
    ViewPerson,
)

router = APIRouter()
_principal = Depends(get_real_principal)
_service = Depends(Provide[ApplicationContainer.v1_container.commercial_view_service])

Kind = Literal["seller", "coordinator", "director"]


class ViewResponse(BaseModel):
    """The person the caller is acting as."""

    kind: Kind
    kind_label: str
    code: str
    name: str | None
    email: str | None
    # Whether they have a platform user: their own roles apply; otherwise the role of Comercial
    # named in ``role_name``.
    has_user: bool
    role_name: str
    started_at: datetime
    expires_at: datetime


class StateResponse(BaseModel):
    """Whether the caller may use the view, and the one they are in."""

    can_use: bool
    active: ViewResponse | None


class PersonResponse(BaseModel):
    kind: Kind
    code: str
    name: str | None
    email: str | None
    team: str | None
    has_user: bool


class StartRequest(BaseModel):
    kind: Kind
    code: str = Field(min_length=1, max_length=30)


def _view(view: ActiveView) -> ViewResponse:
    subject = view.subject
    return ViewResponse(
        kind=subject.kind,  # type: ignore[arg-type]
        kind_label=KIND_LABELS[subject.kind],
        code=subject.code,
        name=subject.name,
        email=subject.email,
        has_user=subject.user_id is not None,
        role_name=subject.role_name,
        started_at=view.started_at,
        expires_at=view.expires_at,
    )


def _person(person: ViewPerson) -> PersonResponse:
    return PersonResponse(
        kind=person.kind,  # type: ignore[arg-type]
        code=person.code,
        name=person.name,
        email=person.email,
        team=person.team,
        has_user=person.has_user,
    )


def _set_cookie(response: Response, max_age: int) -> None:
    settings = get_settings()
    response.set_cookie(
        VIEW_COOKIE_NAME,
        "1",
        max_age=max_age,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=settings.AUTH_COOKIE_SAMESITE,  # type: ignore[arg-type]
        domain=settings.AUTH_COOKIE_DOMAIN or None,
        path="/",
    )


def _clear_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(VIEW_COOKIE_NAME, path="/", domain=settings.AUTH_COOKIE_DOMAIN or None)


@router.get("", response_model=StateResponse, summary="Whether I may use the commercial view")
@inject
async def state(
    response: Response,
    principal: Principal = _principal,
    service: CommercialViewService = _service,
) -> StateResponse:
    """Si quien llama puede usar la vista comercial y la persona que está viendo."""

    active = await service.current(principal)
    if active is None:
        _clear_cookie(response)
    return StateResponse(
        can_use=await service.can_use(principal), active=_view(active) if active else None
    )


@router.get("/people", response_model=list[PersonResponse], summary="People to act as")
@inject
async def people(
    kind: Kind = "seller",
    q: str | None = Query(None, max_length=100),  # noqa: B008 - FastAPI's own idiom
    principal: Principal = _principal,
    service: CommercialViewService = _service,
) -> list[PersonResponse]:
    """Vendedores activos, coordinadores o directores del maestro comercial (hasta 50)."""

    return [_person(person) for person in await service.people(principal, kind, q)]


@router.post("", response_model=ViewResponse, summary="Act as a person of the commercial master")
@inject
async def start(
    payload: StartRequest,
    response: Response,
    principal: Principal = _principal,
    service: CommercialViewService = _service,
) -> ViewResponse:
    """Entra a la vista comercial como esa persona, por ocho horas o hasta salir."""

    view = await service.start(principal, payload.kind, payload.code)
    _set_cookie(response, service.ttl)
    return _view(view)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Leave the commercial view")
@inject
async def stop(
    principal: Principal = _principal,
    service: CommercialViewService = _service,
) -> Response:
    """Sale de la vista comercial."""

    await service.stop(principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_cookie(response)
    return response


__all__ = ["router"]
