"""The pickup order asked of the sales executive, and the «OR: número» they answer."""

import uuid
from dataclasses import replace

import pytest

from app.core.errors import ConflictError, InvalidInputError
from app.modules.pqrsf.application.pickup_orders import PickupOrderService
from app.modules.pqrsf.domain.notifications import FAILED, PICKUP_ORDER_REQUEST
from app.modules.pqrsf.domain.pickup_orders import (
    clean_executive_email,
    find_pickup_order_number,
)
from app.modules.pqrsf.domain.timeline import (
    EVENT_PICKUP_ORDER_RECEIVED,
    EVENT_PICKUP_ORDER_REQUESTED,
)
from tests.modules.pqrsf.test_tracking import Setup, _read_case

EXECUTIVE = "edison.garzon@jdh.com.co"


class FakeNotifications:
    def __init__(self) -> None:
        self.items: dict = {}

    async def enqueue(self, notification):
        self.items[notification.id] = notification
        return True

    async def list_for_case(self, case_id, kind):
        return [n for n in self.items.values() if n.case_id == case_id and n.kind == kind]

    async def get_notification(self, notification_id):
        return self.items.get(notification_id)

    async def save_notification(self, notification):
        self.items[notification.id] = notification


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("OR: 12347", "12347"),
        ("Cordial saludo, se genera OR con #12347 para su validación", "12347"),
        ("O.R. 5566", "5566"),
        ("OR No. 998877", "998877"),
        ("Or 4455\nGracias", "4455"),
        ("Gracias, quedo atento", None),
        ("Revisar la orden 12347", None),
        ("one or 2026 items", None),
    ],
)
def test_the_number_is_read_after_or(text: str, number: str | None) -> None:
    assert find_pickup_order_number(text) == number


def test_the_executive_is_a_corporate_mailbox() -> None:
    assert clean_executive_email(" Edison.Garzon@JDH.com.co ") == EXECUTIVE
    for value, message in (
        (None, "no tiene ejecutivo"),
        ("persona@gmail.com", "@jdh.com.co"),
        ("sin-arroba", "no es válido"),
    ):
        with pytest.raises(InvalidInputError, match=message):
            clean_executive_email(value)


async def _requested(s: Setup) -> tuple[uuid.UUID, PickupOrderService, FakeNotifications]:
    case_id = await _read_case(s)
    s.cases.cases[case_id] = replace(s.cases.cases[case_id], sales_executive_email=EXECUTIVE)
    notifications = FakeNotifications()
    service = PickupOrderService(s.service, notifications)
    await service.request(case_id, s.responsible, note="Cliente pide recoger mañana")
    return case_id, service, notifications


@pytest.mark.asyncio
async def test_asking_the_executive_emails_them_and_moves_the_case() -> None:
    s = Setup()

    case_id, service, notifications = await _requested(s)

    [email] = notifications.items.values()
    assert email.kind == PICKUP_ORDER_REQUEST and email.recipient_email == EXECUTIVE
    assert email.subject.startswith(f"[{s.cases.cases[case_id].code}] Solicitud de orden")
    assert "OR: número de la orden" in email.body
    asked = [e for e in s.cases.events if e.event_type == EVENT_PICKUP_ORDER_REQUESTED]
    assert asked[0].data["to"] == [EXECUTIVE]
    assert s.cases.cases[case_id].status.code == "en_curso"
    assert await service.list_sent(case_id, s.responsible) == [email]


@pytest.mark.asyncio
async def test_the_answer_of_the_executive_sets_the_pickup_order() -> None:
    s = Setup()
    case_id, _, _ = await _requested(s)

    stranger = await s.service.register_pickup_order_reply(
        case_id, uuid.uuid4(), "otro@jdh.com.co", "OR: 111"
    )
    no_number = await s.service.register_pickup_order_reply(
        case_id, uuid.uuid4(), EXECUTIVE, "La estoy generando"
    )
    number = await s.service.register_pickup_order_reply(
        case_id, uuid.uuid4(), EXECUTIVE.upper(), "Listo.\nOR: 12347"
    )

    assert (stranger, no_number, number) == (None, None, "12347")
    case = s.cases.cases[case_id]
    assert (case.pickup_order_requested, case.pickup_order_number) == ("yes", "12347")
    received = [e for e in s.cases.events if e.event_type == EVENT_PICKUP_ORDER_RECEIVED]
    assert received[0].data["number"] == "12347" and received[0].data["from"] == EXECUTIVE


@pytest.mark.asyncio
async def test_a_case_with_its_pickup_order_is_not_asked_again() -> None:
    s = Setup()
    case_id, service, _ = await _requested(s)
    await s.service.register_pickup_order_reply(case_id, uuid.uuid4(), EXECUTIVE, "OR: 7")

    assert s.cases.cases[case_id].pickup_order_number is None  # 1 digit is not an order
    await s.service.register_pickup_order_reply(case_id, uuid.uuid4(), EXECUTIVE, "OR: 7788")
    with pytest.raises(ConflictError, match="ya tiene la orden de recogida 7788"):
        await service.request(case_id, s.responsible)


@pytest.mark.asyncio
async def test_only_a_failed_request_is_retried() -> None:
    s = Setup()
    case_id, service, notifications = await _requested(s)
    [email] = notifications.items.values()

    with pytest.raises(ConflictError):
        await service.retry(case_id, email.id, s.responsible)
    email.status = FAILED
    retried = await service.retry(case_id, email.id, s.responsible)
    assert retried.status == "pending" and retried.attempts == 0
