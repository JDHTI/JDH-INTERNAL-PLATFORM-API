"""HTTP contract of the intake v2: the internal form, lots and the executives list."""

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.pqrsf.domain.entities import CHANNEL_INTERNAL, CHANNEL_PUBLIC, Responsible
from tests.modules.pqrsf.test_comments_http import OpenRedis
from tests.modules.projects.test_live_http import USER, StubIdentity, settings  # noqa: F401


class StubService:
    """Records what the routes hand to the service."""

    max_attachment_bytes = 1024
    max_video_bytes = 1024

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def create_request(self, **values):
        self.calls.append(values)
        request = SimpleNamespace(
            id=uuid.uuid4(), reference="PQRSF-x", created_at=datetime(2026, 12, 3, tzinfo=UTC)
        )
        return SimpleNamespace(
            request=request, tracking_code="SNC26BG0001", handled_as="case", delivered=[]
        )

    async def list_executives(self):
        return [Responsible("V01", "Laura Gómez", "laura.gomez@jdh.com.co")]


@pytest.fixture
def service():
    return StubService()


@pytest.fixture
def client(settings, service):  # noqa: F811
    app = create_app(settings)
    container = app.state.container.v1_container
    with (
        app.state.container.redis.override(OpenRedis()),
        container.identity_service.override(StubIdentity(settings)),
        container.pqrsf_service.override(service),
        TestClient(app) as test_client,
    ):
        yield test_client


def _form() -> dict[str, str]:
    return {
        "request_type_id": str(uuid.uuid4()),
        "site_id": str(uuid.uuid4()),
        "business_name": "Comercial SAS",
        "nit": "900123456",
        "address": "Cra 1",
        "department": "Antioquia",
        "city": "Medellín",
        "accepts_data_policy": "true",
        "products": json.dumps(
            [
                {
                    "invoice_number": "FEV-1",
                    "sku": "9834",
                    "lots": [
                        {"lot": "L1", "expiry_date": "2027-01-10", "affected_quantity": 2},
                        {"lot": "L2", "affected_quantity": 1},
                    ],
                }
            ]
        ),
    }


def test_the_internal_form_takes_who_writes_from_the_session(client, service, settings) -> None:  # noqa: F811
    client.cookies.set(settings.AUTH_ACCESS_COOKIE_NAME, "valid")

    response = client.post(
        "/api/v1/pqrsf/internal-requests",
        data=_form(),
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )

    assert response.status_code == 201, response.text
    assert response.json()["tracking_code"] == "SNC26BG0001"
    [call] = service.calls
    assert (call["channel"], call["submitted_by_user_id"]) == (CHANNEL_INTERNAL, USER.id)
    assert (call["email"], call["full_name"]) == (USER.email, USER.name)
    assert call["accepts_data_policy"] is True
    assert [(p.lot, p.affected_quantity) for p in call["products"]] == [("L1", 2), ("L2", 1)]


def test_the_internal_form_needs_a_session(client) -> None:
    response = client.post(
        "/api/v1/pqrsf/internal-requests",
        data=_form(),
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )

    assert response.status_code == 401


def test_the_public_form_still_asks_who_writes(client, service) -> None:
    response = client.post(
        "/api/v1/public/pqrsf/requests",
        data={**_form(), "full_name": "Ana Pérez", "email": "ana@example.com"},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )

    assert response.status_code == 201, response.text
    [call] = service.calls
    assert (call["channel"], call["submitted_by_user_id"]) == (CHANNEL_PUBLIC, None)
    assert call["email"] == "ana@example.com"


def test_the_executives_list_never_shows_their_email(client) -> None:
    response = client.get("/api/v1/public/pqrsf/executives")

    assert response.json() == [{"code": "V01", "name": "Laura Gómez"}]
