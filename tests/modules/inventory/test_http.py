"""Inventarios over HTTP with the real permission gates."""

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

REAL_PERMISSION_GATES = True
BASE = "/api/v1/inventory"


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
def source() -> FakeStockSource:
    return FakeStockSource()


@pytest.fixture
def client(world, source):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    service = InventoryService(source, FixedCalendar())
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.inventory_service.override(service),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_a_reader_of_the_module_sees_the_table_by_center(client, world) -> None:
    world.caller = world.member("compras@jdh.com.co", [("inventarios", "read")])

    response = client.get(
        f"{BASE}/summary",
        # An old screen may still send its window and basis: they are ignored, always 30 calendar
        # days.
        params=[
            ("segments", "bp"),
            ("segments", "bsp"),
            ("window_days", "90"),
            ("basis", "habiles"),
        ],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["filters"]["segments"] == ["bp", "bsp"]
    assert body["filters"]["window_days"] == 30
    assert body["filters"]["basis"] == "calendario"
    assert body["window"] == {
        "since": "2026-11-07",
        "until": "2026-12-06",
        "calendar_days": 30,
        # Without the four Sundays of November, the 16th (a holiday) and December's 6th.
        "working_days": 24,
    }
    assert body["by"] == "co"
    assert [row["co"] for row in body["rows"]] == ["001", "003"]
    assert [row["key"] for row in body["rows"]] == ["001", "003"]
    assert body["total"]["name"] == "Nacional" and body["total"]["key"] is None
    assert [segment["code"] for segment in body["segments"]] == [
        "bp",
        "bsp",
        "promocional",
        "otras",
    ]


def test_a_breakdown_by_single_warehouses(client, world, source) -> None:
    world.caller = world.member("compras@jdh.com.co", [("inventarios", "read")])

    response = client.get(
        f"{BASE}/summary",
        params=[("by", "bodega"), ("segments", "bp"), ("warehouses", "MDE25")],
    )

    assert response.status_code == 200
    assert response.json()["filters"]["warehouses"] == ["MDE25"]
    _, filters, _, by = source.asked[-1]
    assert by == "bodega" and filters.segments == ("bp",) and filters.warehouses == ("MDE25",)


def test_the_references_and_the_options(client, world, source) -> None:
    world.caller = world.member("compras@jdh.com.co", [("inventarios", "read")])

    items = client.get(
        f"{BASE}/items", params={"status": "agotada", "co": "001", "grain": "bodega"}
    )
    options = client.get(f"{BASE}/options")

    assert items.status_code == 200 and items.json()["total"] == 1
    assert items.json()["items"][0]["sku"] == "10360"
    assert items.json()["items"][0]["warehouse"] == "MDE1"
    assert source.asked[-1][3] is True  # by warehouse
    assert options.status_code == 200
    assert options.json()["channels"] == ["RESTAURANTES"]
    assert options.json()["warehouses"][0]["segment"] == "bp"


def test_someone_without_the_key_opens_nothing(client, world) -> None:
    world.caller = world.member("otro@jdh.com.co", [("nivel-servicio", "read")])

    assert client.get(f"{BASE}/summary").status_code == 403
    assert client.get(f"{BASE}/items").status_code == 403
    assert client.get(f"{BASE}/options").status_code == 403


def test_wrong_values_are_refused(client, world) -> None:
    world.caller = world.member("compras@jdh.com.co", [("inventarios", "read")])

    assert client.get(f"{BASE}/summary", params={"segments": "bodega"}).status_code == 422
    assert client.get(f"{BASE}/summary", params={"by": "cliente"}).status_code == 422
    assert client.get(f"{BASE}/items", params={"status": "vencida"}).status_code == 422
