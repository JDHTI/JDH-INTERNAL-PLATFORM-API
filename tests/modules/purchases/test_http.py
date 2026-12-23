"""ODC pendientes and Compras ingresadas over HTTP with the real permission gates."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.inventory.application.service import InventoryService
from app.modules.purchases.application.service import PurchasesService
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.inventory.fakes import FakeStockSource, FixedCalendar
from tests.modules.purchases.fakes import TODAY, FakeLeadTimes, FakePurchaseSource

REAL_PERMISSION_GATES = True
BASE = "/api/v1/purchases"


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.areas = AreaService(FakeAreaRepository(), self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        self.caller = self.admin
        asyncio.run(
            self.areas.create_area(
                CreateAreaCommand(slug="abastecimiento", name="Abastecimiento"), self.admin
            )
        )

    def member(self, email: str, grants: list[tuple[str, str]]):
        person = self.directory.sign_in(email)
        role = asyncio.run(self.areas.create_role("abastecimiento", f"Rol {email}", self.admin))
        asyncio.run(self.areas.set_role_permissions("abastecimiento", role.id, grants, self.admin))
        asyncio.run(self.areas.add_member("abastecimiento", email, role.id, self.admin))
        return person


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def client(world):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    purchases = PurchasesService(FakePurchaseSource(), FakeLeadTimes(), today=lambda: TODAY)
    inventory = InventoryService(FakeStockSource(), FixedCalendar())
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.purchases_service.override(purchases),
        v1.inventory_service.override(inventory),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_the_pending_orders_reader_sees_only_its_view_and_the_options(client, world) -> None:
    world.caller = world.member("compras@jdh.com.co", [("odc-pendientes", "read")])

    summary = client.get(f"{BASE}/pending/summary")
    lines = client.get(f"{BASE}/pending/lines", params={"bucket": "61+"})

    assert summary.status_code == 200
    body = summary.json()
    assert body["by"] == "proveedor" and body["total"]["lines"] == 4
    assert [bucket["label"] for bucket in body["buckets"]] == ["0-15", "16-30", "31-60", "61+"]
    assert lines.status_code == 200 and lines.json()["items"][0]["document"] == "OCI-43"
    assert client.get("/api/v1/inventory/options").status_code == 200
    assert client.get(f"{BASE}/received/summary").status_code == 403
    assert client.get("/api/v1/inventory/summary").status_code == 403


def test_the_purchases_received_reader_sees_only_its_view(client, world) -> None:
    world.caller = world.member("compras@jdh.com.co", [("compras-ingresadas", "read")])

    response = client.get(f"{BASE}/received/summary", params={"since": "2026-01", "by": "co"})

    assert response.status_code == 200
    body = response.json()
    assert (body["since"], body["until"], body["data_until"]) == (
        "2026-01-01",
        "2026-12-07",
        "2026-12-05",
    )
    assert [row["name"] for row in body["rows"]] == ["ANTIOQUIA", "CENTRO"]
    assert client.get(f"{BASE}/pending/summary").status_code == 403
    month = client.get(f"{BASE}/received/summary", params={"year": "2025", "month": "2"}).json()
    assert (month["since"], month["until"]) == ("2025-02-01", "2025-02-28")


def test_the_pending_orders_of_a_year(client, world) -> None:
    world.caller = world.member("compras@jdh.com.co", [("odc-pendientes", "read")])

    every = client.get(f"{BASE}/pending/lines").json()
    this_year = client.get(f"{BASE}/pending/lines", params={"year": "2026"}).json()

    assert every["total"] == 4 and this_year["total"] == 3
    assert "OCI-43" not in {item["document"] for item in this_year["items"]}


def test_the_downloads_are_csv_for_excel(client, world) -> None:
    world.caller = world.member(
        "compras@jdh.com.co", [("odc-pendientes", "read"), ("compras-ingresadas", "read")]
    )

    pending = client.get(f"{BASE}/pending/export")
    received = client.get(f"{BASE}/received/export", params={"by": "mes"})

    assert pending.status_code == 200 and pending.headers["content-type"].startswith("text/csv")
    text = pending.content.decode("utf-8")
    assert text.startswith("﻿Orden;Estado;C.O.")
    assert text.splitlines()[1].startswith("OCI-43;")  # the oldest first
    assert "odc-pendientes-2026-12-07.csv" in pending.headers["content-disposition"]
    rows = received.content.decode("utf-8").splitlines()
    assert rows[-1].startswith(";Total;30,00;")  # the total last, decimal comma


def test_wrong_values_are_refused(client, world) -> None:
    world.caller = world.member(
        "compras@jdh.com.co", [("odc-pendientes", "read"), ("compras-ingresadas", "read")]
    )

    assert client.get(f"{BASE}/pending/summary", params={"by": "mes"}).status_code == 422
    assert client.get(f"{BASE}/pending/lines", params={"bucket": "90+"}).status_code == 422
    assert client.get(f"{BASE}/received/summary", params={"since": "2026-13"}).status_code == 422
    assert client.get(f"{BASE}/received/summary", params={"since": "2024-01"}).status_code == 422
    assert client.get(f"{BASE}/received/summary", params={"month": "13"}).status_code == 422
    assert client.get(f"{BASE}/pending/summary", params={"year": "2027"}).status_code == 422
