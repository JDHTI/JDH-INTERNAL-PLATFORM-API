"""HTTP contract of the notifications: the bell, push and Strapi's ingestion."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.fakes import principal
from tests.modules.notifications.conftest import World

BASE = "/api/v1/notifications"
SECRET = "s" * 40
ANA = principal("ana@jdh.com.co")
ADMIN = principal("ti@jdh.com.co", admin=True)


@pytest.fixture
def client():
    world = World()
    world.directory.employee(user_id=ANA.user_id)
    app = create_app(
        Settings(_env_file=None, ENVIRONMENT=Environment.TEST, NOTIFICATIONS_INGEST_SECRET=SECRET)
    )
    app.dependency_overrides[get_current_principal] = lambda: ANA
    with (
        app.state.container.v1_container.notification_service.override(world.service),
        TestClient(app) as test_client,
    ):
        yield test_client, world
    app.dependency_overrides.clear()


def _publication(**fields) -> dict:
    body = {
        "fuente": "EVENTO",
        "fuenteId": "evt-1",
        "slug": "feria",
        "titulo": "Feria de proveedores",
        "resumen": "El jueves",
        "idempotencyKey": "evt-1:2026-11-04T10:00:00Z",
        "audiencia": {"tipo": "TODOS"},
    }
    body.update(fields)
    return body


def test_ingestion_needs_the_shared_secret(client) -> None:
    test_client, _ = client

    missing = test_client.post(f"{BASE}/ingest", json=_publication())
    wrong = test_client.post(
        f"{BASE}/ingest", json=_publication(), headers={"X-Jdh-Ingest-Secret": "x" * 40}
    )
    audiences = test_client.get(f"{BASE}/ingest/audiences")

    assert missing.status_code == wrong.status_code == audiences.status_code == 401


def test_ingestion_without_a_secret_configured_is_off() -> None:
    app = create_app(Settings(_env_file=None, ENVIRONMENT=Environment.TEST))
    with TestClient(app) as test_client:
        response = test_client.post(
            f"{BASE}/ingest", json=_publication(), headers={"X-Jdh-Ingest-Secret": SECRET}
        )
    assert response.status_code == 503


def test_a_publication_reaches_the_bell(client) -> None:
    test_client, _ = client
    headers = {"X-Jdh-Ingest-Secret": SECRET}

    created = test_client.post(f"{BASE}/ingest", json=_publication(), headers=headers)
    retried = test_client.post(f"{BASE}/ingest", json=_publication(), headers=headers)

    assert created.status_code == 200
    assert created.json()["estado"] == "ENVIADA" and created.json()["destinatarios"] == 1
    assert retried.json()["duplicada"] is True
    invalid = test_client.post(
        f"{BASE}/ingest",
        json=_publication(fuenteId="x", audiencia={"tipo": "SEDE"}),
        headers=headers,
    )
    assert invalid.status_code == 422

    feed = test_client.get(BASE, params={"page": 1, "pageSize": 5}).json()
    assert feed["total"] == 1 and feed["no_leidas"] == 1 and feed["pageSize"] == 5
    item = feed["items"][0]
    assert item["titulo"] == "Feria de proveedores" and item["href"] == "/eventos/feria"
    assert item["fuente"] == "EVENTO" and item["leida"] is False

    assert test_client.patch(f"{BASE}/{item['id']}/read").status_code == 204
    assert test_client.get(f"{BASE}/count").json() == {"no_leidas": 0}
    assert test_client.patch(f"{BASE}/read").status_code == 204
    catalog = test_client.get(f"{BASE}/ingest/audiences", headers=headers).json()
    assert catalog["areas"] == [{"nombre": "BI", "empleados": 3}]


async def _alza(world) -> None:
    world.areas.area("comercial", (ANA.user_id, "productos-alzas"))
    await world.service.notify(
        "costos.alza-aprobada", key="alza:1", title="Alza de precios", data={"productos": 2}
    )


def test_the_workspace_bell_shows_platform_notices_and_removes_them(client) -> None:
    test_client, world = client
    # The fakes hold no loop-bound resource: a loop of its own raises the notice.
    asyncio.run(_alza(world))
    headers = {"X-Jdh-Ingest-Secret": SECRET}
    test_client.post(f"{BASE}/ingest", json=_publication(), headers=headers)

    workspace = test_client.get(BASE, params={"ambito": "workspace"}).json()
    assert workspace["total"] == 1
    item = workspace["items"][0]
    assert item["fuente"] == "PLATAFORMA" and item["tipo"] == "costos.alza-aprobada"
    assert item["href"] == "/comercial/maestros/productos?vista=alzas"
    assert item["datos"] == {"productos": 2}
    assert test_client.get(f"{BASE}/count", params={"ambito": "general"}).json() == {"no_leidas": 1}
    assert test_client.get(BASE, params={"ambito": "otro"}).status_code == 422

    assert test_client.patch(f"{BASE}/read", params={"ambito": "workspace"}).status_code == 204
    assert test_client.delete(BASE, params={"ambito": "workspace"}).status_code == 204
    assert test_client.get(BASE, params={"ambito": "workspace"}).json()["total"] == 0
    general = test_client.get(BASE, params={"ambito": "general"}).json()["items"][0]
    assert test_client.delete(f"{BASE}/{general['id']}").status_code == 204
    assert test_client.get(BASE).json()["total"] == 0


def test_ti_sends_a_test_notice_with_an_attachment(client) -> None:
    test_client, world = client
    world.areas.area("comercial", (ANA.user_id, None))
    form = {"area": "comercial", "titulo": "Prueba", "mensaje": "Hola"}
    attachment = {"adjunto": ("circular.pdf", b"%PDF-1.7 x", "application/pdf")}

    refused = test_client.post(f"{BASE}/test", data=form, files=attachment)
    test_client.app.dependency_overrides[get_current_principal] = lambda: ADMIN
    sent = test_client.post(f"{BASE}/test", data=form, files=attachment)
    missing = test_client.post(f"{BASE}/test", data={**form, "area": "otra"})
    test_client.app.dependency_overrides[get_current_principal] = lambda: ANA

    assert refused.status_code == 403 and missing.status_code == 404
    assert sent.status_code == 200
    assert sent.json()["area"] == "comercial" and sent.json()["destinatarios"] == 2
    item = test_client.get(BASE, params={"ambito": "workspace"}).json()["items"][0]
    assert item["tipo"] == "ti.prueba" and item["resumen"] == "Hola"
    assert item["datos"]["adjunto"]["nombre"] == "circular.pdf"
    download = test_client.get(f"{BASE}/{item['id']}/attachment", params={"inline": True})
    assert download.status_code == 200 and download.content == b"%PDF-1.7 x"
    assert download.headers["content-type"] == "application/pdf"
    assert download.headers["content-disposition"].startswith("inline;")
    # Unread: only emptying the whole bell takes it.
    assert test_client.delete(BASE, params={"ambito": "workspace"}).status_code == 204
    assert test_client.get(f"{BASE}/{item['id']}/attachment").status_code == 200
    emptied = test_client.delete(BASE, params={"ambito": "workspace", "todas": True})
    assert emptied.status_code == 204
    assert test_client.get(f"{BASE}/{item['id']}/attachment").status_code == 404


def test_push_subscriptions(client) -> None:
    test_client, world = client

    assert test_client.get(f"{BASE}/push/public-key").json() == {"clave": "public-key"}
    subscribed = test_client.post(
        f"{BASE}/push/subscriptions",
        json={"endpoint": "https://push.test/a", "p256dh": "k", "auth": "a"},
    )
    assert subscribed.status_code == 204 and "https://push.test/a" in world.repository.subs
    removed = test_client.delete(
        f"{BASE}/push/subscriptions", params={"endpoint": "https://push.test/a"}
    )
    assert removed.status_code == 204 and world.repository.subs == {}
