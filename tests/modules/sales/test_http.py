"""Ventas y márgenes over HTTP with the real permission gates."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.inventory.application.service import InventoryService
from app.modules.sales.application.service import SalesService
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.inventory.fakes import FakeStockSource, FixedCalendar
from tests.modules.sales.fakes import NOW, TODAY, FakeSalesRepository, FakeSalesSource

REAL_PERMISSION_GATES = True
BASE = "/api/v1/sales"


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
def repository() -> FakeSalesRepository:
    return FakeSalesRepository(loaded=[date(2026, 11, 1)])


@pytest.fixture
def client(world, repository):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    sales = SalesService(
        repository,
        FakeSalesSource(),
        today=lambda: TODAY,
        start_date=date(2026, 1, 1),
        clock=lambda: NOW,
    )
    inventory = InventoryService(FakeStockSource(), FixedCalendar())
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.sales_service.override(sales),
        v1.inventory_service.override(inventory),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_a_reader_sees_the_cards_the_series_and_the_breakdown(client, world, repository) -> None:
    world.caller = world.member("bi@jdh.com.co", [("ventas-margenes", "read")])

    summary = client.get(
        f"{BASE}/summary",
        params=[("since", "2026-11-01"), ("grain", "dia"), ("segments", "bp")],
    )
    breakdown = client.get(f"{BASE}/breakdown", params={"by": "canal", "discounts": "incluir"})

    assert summary.status_code == 200
    body = summary.json()
    assert body["grain"] == "dia" and body["filters"]["segments"] == ["bp"]
    assert body["totals"]["sales"] == "400" and body["totals"]["margin"] == "70"
    assert body["filters"]["discounts"] == "excluir"
    assert breakdown.status_code == 200
    rows = breakdown.json()["rows"]
    assert rows[1]["name"] == "Sin canal" and rows[0]["share"] == "0.75"
    assert repository.asked[-2][1].include_discounts is True
    assert client.get("/api/v1/inventory/options").status_code == 200
    assert client.get(f"{BASE}/status").json()["months"][0]["month"] == "2026-11-01"


def test_a_year_goes_by_month_and_one_month_by_day(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("ventas-margenes", "read")])

    year = client.get(f"{BASE}/summary", params={"year": "2026"}).json()
    month = client.get(f"{BASE}/summary", params={"year": "2026", "month": "11"}).json()
    # The year and month win over a range of days an old screen may still send.
    both = client.get(
        f"{BASE}/summary", params={"since": "2026-03-01", "until": "2026-03-05", "month": "11"}
    ).json()

    assert year["grain"] == "mes" and year["filters"]["since"] == "2026-01-01"
    assert month["grain"] == "dia"
    assert (month["filters"]["since"], month["filters"]["until"]) == ("2026-11-01", "2026-11-30")
    assert (both["filters"]["since"], both["filters"]["until"]) == ("2026-11-01", "2026-11-30")
    assert client.get(f"{BASE}/summary", params={"month": "13"}).status_code == 422
    assert client.get(f"{BASE}/summary", params={"year": "2099"}).status_code == 422


def test_the_breakdown_downloads_as_csv(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("ventas-margenes", "read")])

    response = client.get(f"{BASE}/breakdown/export", params={"by": "co"})

    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    lines = response.content.decode("utf-8").splitlines()
    assert lines[0].startswith("﻿Clave;Nombre;Venta")
    assert lines[1].startswith("001;ANTIOQUIA;300,0000;240,0000;60,0000;0,2000")
    assert lines[-1].startswith(";Total;400,0000")


def test_someone_without_the_key_opens_nothing(client, world) -> None:
    world.caller = world.member("otro@jdh.com.co", [("inventarios", "read")])

    assert client.get(f"{BASE}/summary").status_code == 403
    assert client.get(f"{BASE}/breakdown").status_code == 403
    assert client.get(f"{BASE}/status").status_code == 403


def test_wrong_values_are_refused(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("ventas-margenes", "read")])

    assert client.get(f"{BASE}/summary", params={"grain": "semana"}).status_code == 422
    assert client.get(f"{BASE}/breakdown", params={"by": "cliente"}).status_code == 422
    assert (
        client.get(
            f"{BASE}/summary", params={"since": "2026-05-01", "until": "2026-04-01"}
        ).status_code
        == 422
    )
