"""HTTP contract of the proof attached to an internal support request."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.supplier_supports.application.internal_requests import (
    InternalRequestLinks,
    InternalRequestService,
)
from app.modules.supplier_supports.application.request_attachments import (
    InternalRequestAttachmentService,
)
from tests.modules.supplier_supports.conftest import FakeLookup, FakeManagers, FixedCalendar
from tests.modules.supplier_supports.test_internal_requests import (
    DESIGNATED,
    QUOTER,
    REVIEWER,
    FakeAccess,
    FakeRepository,
    ask,
)
from tests.modules.supplier_supports.test_request_attachments import FakeRequestAttachments

BASE = "/api/v1/internal-support-requests"
PNG = ("aprobacion.png", b"\x89PNG screenshot", "image/png")
PDF = ("correo.pdf", b"%PDF-1.7", "application/pdf")


@pytest.fixture
def requests_service() -> InternalRequestService:
    repository = FakeRepository()
    links = InternalRequestLinks(
        repository, FakeManagers([REVIEWER.email]), FakeManagers([DESIGNATED.email])
    )
    return InternalRequestService(repository, links, FakeAccess(), FakeLookup(), FixedCalendar())


@pytest.fixture
def client(requests_service, doc_store):
    proofs = InternalRequestAttachmentService(
        requests_service, FakeRequestAttachments(doc_store), doc_store, max_file_bytes=1024
    )
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: REVIEWER
    container = app.state.container.v1_container
    with (
        container.internal_support_request_service.override(requests_service),
        container.internal_support_request_attachment_service.override(proofs),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def as_(client: TestClient, principal) -> TestClient:
    client.app.dependency_overrides[get_current_principal] = lambda: principal
    return client


async def test_upload_list_view_and_remove(client, requests_service) -> None:
    request = await ask(requests_service)
    url = f"{BASE}/{request.id}/attachments"

    created = client.post(
        url, files=[("files", PNG), ("files", PDF)], data={"description": "Correo BI"}
    )

    assert created.status_code == 201
    body = created.json()
    assert len(body) == 2
    first = body[0]
    assert set(first) == {
        "document_id",
        "name",
        "original_filename",
        "extension",
        "content_type",
        "size_bytes",
        "uploaded_by",
        "uploaded_at",
        "linked_by",
        "linked_at",
    }
    assert first["linked_by"] == REVIEWER.email

    # The author reads the request: they list and open the proofs, but do not change them.
    as_(client, QUOTER)
    listed = client.get(url)
    assert listed.status_code == 200 and len(listed.json()) == 2
    shown = client.get(f"{url}/{first['document_id']}/view")
    saved = client.get(f"{url}/{first['document_id']}/view", params={"download": "true"})
    assert shown.status_code == 200 and shown.json()["inline"] is True
    assert shown.json()["url"].endswith("inline") and shown.json()["expires_in"] == 300
    assert saved.json()["inline"] is False and saved.json()["url"].endswith("attachment")
    assert client.post(url, files=[("files", PNG)]).status_code == 403
    assert client.delete(f"{url}/{first['document_id']}").status_code == 403

    as_(client, REVIEWER)
    assert client.delete(f"{url}/{first['document_id']}").status_code == 204
    assert client.delete(f"{url}/{first['document_id']}").status_code == 404
    assert client.get(f"{url}/{first['document_id']}/view").status_code == 404
    assert len(client.get(url).json()) == 1


async def test_a_decided_request_takes_the_proof_too(client, requests_service) -> None:
    request = await ask(requests_service, items=[("1128", Decimal("0.16"))])
    approved = client.post(
        f"{BASE}/{request.id}/approve",
        json={
            "version": 1,
            "decision": "persistente",
            "items": [{"sku": "1128", "approved_margin_pct": "0.14"}],
        },
    )
    assert approved.status_code == 200 and approved.json()["attachments_count"] == 0

    created = client.post(f"{BASE}/{request.id}/attachments", files=[("files", PNG)])

    assert created.status_code == 201 and len(created.json()) == 1


async def test_bad_requests(client, requests_service) -> None:
    request = await ask(requests_service)
    url = f"{BASE}/{request.id}/attachments"

    no_file = client.post(url, data={"description": "x"})
    assert no_file.status_code == 422 and "al menos un archivo" in no_file.json()["detail"]
    unknown = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"{BASE}/{unknown}/attachments").status_code == 404
    assert client.post(f"{BASE}/{unknown}/attachments", files=[("files", PNG)]).status_code == 404
    assert client.get(f"{url}/{unknown}/view").status_code == 404
