"""The pickup order (OR) asked of the sales executive from a case."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.pqrsf.application.pickup_orders import PickupOrderService
from app.modules.pqrsf.domain.notifications import Notification
from app.modules.pqrsf.presentation.tracking_router import CaseEventResponse, _event

router = APIRouter(prefix="/pqrsf")
_service = Depends(Provide[ApplicationContainer.v1_container.pqrsf_pickup_order_service])
_principal = Depends(get_current_principal)
_PATH = "/cases/{case_id}/pickup-order-requests"


class PickupOrderRequest(BaseModel):
    """Who to ask (by default the case's executive) and a line for them."""

    to: str | None = Field(default=None, max_length=320)
    note: str | None = Field(default=None, max_length=2_000)


class PickupOrderEmailResponse(BaseModel):
    """One request email and where its delivery stands."""

    id: UUID
    event_id: UUID | None
    to: str
    subject: str
    status: Literal["pending", "sent", "failed"]
    attempts: int
    error: str | None
    sent_at: datetime | None
    created_at: datetime | None


class PickupOrderRequestResponse(CaseEventResponse):
    """The timeline entry and the queued email."""

    email: PickupOrderEmailResponse


def _email(item: Notification) -> PickupOrderEmailResponse:
    event_id = item.payload.get("event_id")
    return PickupOrderEmailResponse(
        id=item.id,
        event_id=UUID(event_id) if event_id else None,
        to=item.recipient_email,
        subject=item.subject,
        status=item.status,
        attempts=item.attempts,
        error=item.error,
        sent_at=item.sent_at,
        created_at=item.created_at,
    )


@router.post(
    _PATH,
    response_model=PickupOrderRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ask the sales executive for the pickup order of a case",
)
@inject
async def request_pickup_order(
    case_id: UUID,
    payload: PickupOrderRequest,
    principal: Principal = _principal,
    service: PickupOrderService = _service,
) -> PickupOrderRequestResponse:
    """Email the executive (``to`` or the case's, a corporate address) from PQRSF.

    Only who works the open case, while it has no pickup order number. The executive
    answers in the thread with «OR: número» and the number lands on the case by itself.
    """

    result = await service.request(case_id, principal, to=payload.to, note=payload.note)
    return PickupOrderRequestResponse(
        **_event(result.event).model_dump(), email=_email(result.notification)
    )


@router.get(
    _PATH,
    response_model=list[PickupOrderEmailResponse],
    summary="List the pickup order requests of a case",
)
@inject
async def list_pickup_order_requests(
    case_id: UUID,
    principal: Principal = _principal,
    service: PickupOrderService = _service,
) -> list[PickupOrderEmailResponse]:
    """The requests sent from the case, with their delivery state."""

    return [_email(item) for item in await service.list_sent(case_id, principal)]


@router.post(
    f"{_PATH}/{{notification_id}}/retry",
    response_model=PickupOrderEmailResponse,
    summary="Retry a failed pickup order request",
)
@inject
async def retry_pickup_order_request(
    case_id: UUID,
    notification_id: UUID,
    principal: Principal = _principal,
    service: PickupOrderService = _service,
) -> PickupOrderEmailResponse:
    """Queue again a request whose email gave up."""

    return _email(await service.retry(case_id, notification_id, principal))
