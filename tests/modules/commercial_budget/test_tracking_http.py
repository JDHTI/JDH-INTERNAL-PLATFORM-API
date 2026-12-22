"""Seguimiento de ventas over HTTP, with the real permission gates."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.infrastructure.policies import PermissionPolicy
from app.modules.commercial_budget.application.tracking import TrackingService
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.commercial_budget.fakes import Scopes, rep, sold
from tests.modules.commercial_budget.test_http import World
from tests.modules.commercial_budget.test_tracking_service import FakeSource

REAL_PERMISSION_GATES = True
BASE = "/api/v1/sales-tracking"
ADVISOR = "asesor@jdh.com.co"


@pytest.fixture
def world() -> World:
    world = World()
    world.service.repository.assign("c2", "102", "Luis")
    world.service.warehouse.months["2026-09"].append(sold("c2", "300", "200"))
    world.service.warehouse.rep_list.append(rep("102", "Luis"))
    world.service.scopes = Scopes({ADVISOR: ("102",)})
    asyncio.run(world.service.refresh())
    world.source = FakeSource()
    world.tracking = TrackingService(
        world.service, world.source, PermissionPolicy(world.areas, None, "seguimiento-ventas")
    )
    return world


@pytest.fixture
def client(world):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.sales_tracking_service.override(world.tracking),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_every_member_of_comercial_follows_their_own_sales(client, world) -> None:
    """Without the key granted to their role, nor the budget's."""

    world.caller = world.member("comercial", ADVISOR, [("cotizador", "manage")])

    assert client.get(f"{BASE}/permissions").json() == {"can_read": True, "scope": "team"}
    assert client.get("/api/v1/commercial-budget/2026-09").status_code == 403
    summary = client.get(f"{BASE}/2026-09/summary").json()
    assert float(summary["totals"]["current"]["net"]) == 300
    assert [item["code"] for item in summary["options"]["salespeople"]] == ["102"]
    assert summary["period"]["status"] == "abierto" and summary["missing_months"] == []
    # Another rep's code answers nothing of theirs.
    other = client.get(f"{BASE}/2026-09/summary", params={"salesperson": "101"}).json()
    assert float(other["totals"]["current"]["net"]) == 0

    found = client.post(
        f"{BASE}/2026-09/query",
        json={
            "levels": ["cliente", "proveedor"],
            "path": ["900"],
            "filters": [{"field": "vendedor", "values": ["101", "102"]}],
        },
    )
    assert found.status_code == 200
    body = found.json()
    assert body["level"] == "proveedor" and body["total"] is None and len(body["items"]) == 3
    assert body["items"][1]["label"] == "Fila 1" and "references" in body["items"][1]
    assert {item.code for item in world.source.queries[-1].reps} == {"102"}

    blank = client.get(f"{BASE}/2026-09/summary", params={"team": ""}).json()
    assert float(blank["totals"]["current"]["net"]) == 0

    options = client.post(f"{BASE}/2026-09/options", json={"field": "cliente", "q": "hot"})
    assert options.json() == [{"value": "900", "label": "Hotel", "net": "1"}]


def test_someone_outside_the_areas_reads_nothing(client, world) -> None:
    world.caller = world.directory.sign_in("externo@jdh.com.co")

    assert client.get(f"{BASE}/permissions").json() == {"can_read": False, "scope": "none"}
    assert client.get(f"{BASE}/fields").status_code == 403
    assert client.get(f"{BASE}/periods").status_code == 403
    assert client.get(f"{BASE}/2026-09/summary").status_code == 403
    assert client.post(f"{BASE}/2026-09/query", json={"levels": []}).status_code == 403
    assert client.post(f"{BASE}/2026-09/options", json={"field": "canal"}).status_code == 403


def test_the_fields_the_months_and_a_wrong_question(client, world) -> None:
    fields = client.get(f"{BASE}/fields").json()
    assert {"key": "producto", "label": "Producto", "group": "Producto"} in fields
    assert len(fields) == 20
    assert client.get(f"{BASE}/periods").json()[1]["period"] == "2026-10"

    four = client.post(
        f"{BASE}/2026-09/query", json={"levels": ["cliente", "canal", "marca", "grupo"]}
    )
    assert four.status_code == 422 and "3 niveles" in four.text
    assert (
        client.post(f"{BASE}/2026-09/query", json={"levels": ["cliente"], "sort": "x"}).status_code
        == 422
    )
    whole = client.post(f"{BASE}/2026-09/query", json={"levels": []}).json()
    assert whole["level"] is None and whole["items"] == [] and whole["total"]["net"] == "99"
