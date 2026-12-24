"""Resumen 360 over HTTP with the real permission gates."""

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
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.inventory.fakes import FakeStockSource, FixedCalendar
from tests.modules.summary360.fakes import service

REAL_PERMISSION_GATES = True
BASE = "/api/v1/summary360"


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
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.summary360_service.override(service()),
        v1.inventory_service.override(InventoryService(FakeStockSource(), FixedCalendar())),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_a_reader_sees_the_page_and_the_filters_options(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("resumen-360", "read")])

    response = client.get(BASE, params={"year": "2026"})

    assert response.status_code == 200
    body = response.json()
    assert body["period"] == {
        "since": "2026-01-01",
        "until": "2026-12-07",
        "days": 341,
        "year": 2026,
        "month": None,
    }
    assert body["stock"]["as_of"] == "hoy" and body["stock"]["not_sellable"] == "100"
    assert body["committed_capital"]["total"] == "3210"
    assert body["payables"]["scope"] == "nacional" and body["payables"]["payment_days"] == "150"
    assert body["net_capital"]["value"] == "-400"
    assert body["margins"]["month"]["label"] == "Dic 26"
    assert body["margins"]["period"]["recomposed_margin"] is None
    assert {item["key"] for item in body["to_define"]} == {
        "recomposed_margin",
        "logistics_expense",
        "gmroi",
    }
    assert body["monthly"][10] == {
        "month": "2026-11",
        "closing_stock": "1000",
        "cost_of_sales": "330",
    }
    assert client.get("/api/v1/inventory/options").status_code == 200


def test_a_closed_month_and_a_filter(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("resumen-360", "read")])

    body = client.get(BASE, params={"month": "11", "co": "001"}).json()

    assert body["stock"]["as_of"] == "cierre" and body["net_capital"] is None
    assert body["filters"]["national"] is False


def test_someone_without_the_key_opens_nothing(client, world) -> None:
    world.caller = world.member("otro@jdh.com.co", [("ventas-margenes", "read")])

    assert client.get(BASE).status_code == 403


def test_wrong_values_are_refused(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("resumen-360", "read")])

    assert client.get(BASE, params={"month": "13"}).status_code == 422
    assert client.get(BASE, params={"year": "2027"}).status_code == 422
