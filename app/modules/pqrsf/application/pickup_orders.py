"""Ask the sales executive of a case for the pickup order (OR) by email.

PQRSF does not raise pickup orders: the commercial team does, in the ERP. When a case has
none, whoever works it emails the executive from the PQRSF mailbox with the case data; the
executive answers in the thread with «OR: número» and the email intake stores it in the
case (``CaseTrackingService.register_pickup_order_reply``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from app.core.errors import ConflictError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.pqrsf.application import notification_templates as templates
from app.modules.pqrsf.application.dto import EventView
from app.modules.pqrsf.domain.entities import clean_multiline
from app.modules.pqrsf.domain.notifications import (
    FAILED,
    PENDING,
    PICKUP_ORDER_REQUEST,
    Notification,
)
from app.modules.pqrsf.domain.pickup_orders import clean_executive_email
from app.modules.pqrsf.domain.ports import NotificationRepository
from app.modules.pqrsf.domain.tracking import TrackingCase


class PickupTracking(Protocol):
    """What the request needs from case tracking."""

    async def require_view(self, case_id: UUID, principal: Principal) -> TrackingCase: ...

    async def require_work(self, case_id: UUID, principal: Principal) -> TrackingCase: ...

    async def record_pickup_order_request(
        self, case_id: UUID, principal: Principal, note: str | None, data: dict
    ) -> EventView: ...


@dataclass(frozen=True)
class PickupOrderRequestResult:
    """The timeline entry and the email queued to the executive."""

    event: EventView
    notification: Notification


class PickupOrderService:
    """Email the sales executive for the pickup order of a case."""

    def __init__(
        self,
        tracking: PickupTracking,
        notifications: NotificationRepository,
        wake: Callable[[], None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            tracking (PickupTracking): Access rules and the case timeline.
            notifications (NotificationRepository): The outbox the email goes through.
            wake (Callable[[], None] | None): Wakes the sender so the email leaves at once.
            clock (Callable[[], datetime]): Current instant (replaced in tests).
        """

        self.tracking = tracking
        self.notifications = notifications
        self.wake = wake
        self.clock = clock

    async def request(
        self,
        case_id: UUID,
        principal: Principal,
        *,
        to: str | None = None,
        note: str | None = None,
    ) -> PickupOrderRequestResult:
        """Ask the executive for the pickup order of an open case.

        Only who works the case, and only while it has no pickup order number. The email
        goes to ``to`` or, by default, to the executive of the case (a corporate mailbox).

        Args:
            case_id (UUID): Case identifier.
            principal (Principal): Who works the case.
            to (str | None): Another corporate address than the case's executive.
            note (str | None): A line for the executive.

        Returns:
            PickupOrderRequestResult: The timeline entry and the queued email.

        Raises:
            ConflictError: The case is closed or already has its pickup order.
            InvalidInputError: No corporate address to write to.
        """

        case = await self.tracking.require_work(case_id, principal)
        if case.is_closed:
            raise ConflictError("El caso está finalizado: no se puede pedir la orden de recogida")
        if case.pickup_order_requested == "yes" and case.pickup_order_number:
            raise ConflictError(f"El caso ya tiene la orden de recogida {case.pickup_order_number}")
        recipient = clean_executive_email(to or case.sales_executive_email)
        text = clean_multiline(note, "nota", 2_000)
        notification_id = uuid4()
        event = await self.tracking.record_pickup_order_request(
            case.id,
            principal,
            text,
            {"to": [recipient], "notification_id": str(notification_id)},
        )
        subject, body = templates.pickup_order_request(
            case, case.products, principal.display_name or principal.email, text
        )
        notification = Notification(
            id=notification_id,
            kind=PICKUP_ORDER_REQUEST,
            recipient_email=recipient,
            recipient_user_id=None,
            subject=subject,
            body=body,
            case_id=case.id,
            dedupe_key=f"{PICKUP_ORDER_REQUEST}:{event.event.id}",
            next_attempt_at=self.clock(),
            payload={"event_id": str(event.event.id)},
        )
        await self.notifications.enqueue(notification)
        if self.wake is not None:
            self.wake()
        return PickupOrderRequestResult(event, notification)

    async def list_sent(self, case_id: UUID, principal: Principal) -> list[Notification]:
        """The pickup order requests of a case, with their delivery state."""

        case = await self.tracking.require_view(case_id, principal)
        return await self.notifications.list_for_case(case.id, PICKUP_ORDER_REQUEST)

    async def retry(
        self, case_id: UUID, notification_id: UUID, principal: Principal
    ) -> Notification:
        """Queue again a request whose email failed."""

        await self.tracking.require_work(case_id, principal)
        item = await self.notifications.get_notification(notification_id)
        if item is None or item.case_id != case_id or item.kind != PICKUP_ORDER_REQUEST:
            raise NotFoundError("Solicitud de orden de recogida no encontrada")
        if item.status != FAILED:
            raise ConflictError("Solo se reintenta una solicitud que falló")
        item.status, item.attempts, item.error = PENDING, 0, None
        item.next_attempt_at = self.clock()
        await self.notifications.save_notification(item)
        if self.wake is not None:
            self.wake()
        return item
