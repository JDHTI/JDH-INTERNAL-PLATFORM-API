"""HTTP contract of ``/api/v1/margin-rules``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.margin_rules.conftest import MARGIN_MANAGER, MARGIN_READER
from tests.modules.supplier_supports.conftest import person

BASE = "/api/v1/margin-rules"


class AllowAll:
    async def allow_sliding_window(self, bucket, limit, window):
        return SimpleNamespace(allowed=True, count=1, retry_after=0)

    async def close(self):
        return None


def build(service, email):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: person(email)
    return app


@pytest.fixture
def client(margin_service):
    app = build(margin_service, MARGIN_MANAGER)
    container = app.state.container
    with (
        container.redis.override(AllowAll()),
        container.v1_container.margin_rules_service.override(margin_service),
        TestClient(app) as test_client,
    ):
        yield test_client


@pytest.fixture
def reader_client(margin_service):
    app = build(margin_service, MARGIN_READER)
    container = app.state.container
    with (
        container.redis.override(AllowAll()),
        container.v1_container.margin_rules_service.override(margin_service),
        TestClient(app) as test_client,
    ):
        yield test_client


def test_permissions_endpoint_open(client, reader_client):
    assert client.get(f"{BASE}/permissions").json() == {"can_read": True, "can_manage": True}
    assert reader_client.get(f"{BASE}/permissions").json() == {
        "can_read": True,
        "can_manage": False,
    }


def test_create_exception_returns_recompute(client):
    saved = client.put(
        f"{BASE}/suppliers/233",
        json={"food": "18", "mayoristas": 0.13, "masivo_food": 0.15, "market": 0.18},
    )
    assert saved.status_code == 200
    assert saved.json()["supplier"]["mayoristas"] in ("0.13", "0.130000")
    assert saved.json()["recompute"]["changed"] == 2

    created = client.post(
        f"{BASE}/exceptions",
        json={"supplier_code": "233", "scope": "grupo", "value": "DISPENSADORES", "margin": 10},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["exception"]["channel"] is None and body["recompute"]["changed"] == 1

    duplicate = client.post(
        f"{BASE}/exceptions",
        json={"supplier_code": "233", "scope": "grupo", "value": "dispensadores", "margin": 11},
    )
    assert duplicate.status_code == 409

    overview = client.get(BASE).json()
    assert [item["supplier_code"] for item in overview["suppliers"]] == ["233"]
    assert len(overview["exceptions"]) == 1
    assert {item["supplier_code"] for item in overview["unconfigured"]} == {"70", "1259"}

    exception_id = body["exception"]["id"]
    changed = client.put(
        f"{BASE}/exceptions/{exception_id}",
        json={
            "supplier_code": "233",
            "scope": "grupo",
            "value": "DISPENSADORES",
            "channel": "mayoristas",
            "margin": "0.11",
        },
    )
    assert changed.status_code == 200 and changed.json()["exception"]["channel"] == "mayoristas"
    assert client.delete(f"{BASE}/exceptions/{exception_id}").status_code == 200
    assert client.delete(f"{BASE}/exceptions/{exception_id}").status_code == 404
    assert client.get(f"{BASE}/options", params={"scope": "grupo"}).json() == [
        "DISPENSADORES",
        "PAPEL",
    ]
    assert client.post(f"{BASE}/recompute").json()["changed"] == 0
    template = client.get(f"{BASE}/suppliers/template")
    assert template.status_code == 200 and template.content[:2] == b"PK"


def test_read_only_cannot_write(reader_client):
    assert reader_client.get(BASE).status_code == 200
    assert reader_client.put(f"{BASE}/suppliers/233", json={"food": 18}).status_code == 403
    response = reader_client.post(
        f"{BASE}/exceptions", json={"scope": "categoria", "value": "ASEO", "margin": 20}
    )
    assert response.status_code == 403
    assert reader_client.post(f"{BASE}/recompute").status_code == 403


def test_unknown_supplier_and_bad_input(client):
    assert client.put(f"{BASE}/suppliers/999", json={"food": 18}).status_code == 404
    bad = client.post(
        f"{BASE}/exceptions", json={"scope": "categoria", "value": "JUGUETES", "margin": 20}
    )
    assert bad.status_code == 422


def test_many_references_simulate_and_then_apply(client, reader_client):
    body = {"supplier_code": "233", "skus": ["1", "2", "999"], "channel": "food", "margin": "12"}

    preview = client.post(f"{BASE}/exceptions/skus", json=body)

    assert preview.status_code == 200
    assert preview.json()["applied"] is False and preview.json()["created"] == 2
    assert preview.json()["rejected"][0]["sku"] == "999"
    applied = client.post(f"{BASE}/exceptions/skus", params={"apply": "true"}, json=body).json()
    assert applied["applied"] is True and applied["recompute"] is not None
    assert len(client.get(BASE).json()["exceptions"]) == 2
    assert reader_client.post(f"{BASE}/exceptions/skus", json=body).status_code == 403
