"""Nivel de servicio de proveedores over HTTP with the real permission gates: who opens which
view and who changes what."""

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
from app.modules.supplier_service_level.application.service import SupplierServiceLevelService
from app.modules.supplier_service_level.domain.entities import OtifTotals, Totals
from app.modules.supplier_service_level.domain.ports import FilterChoices, LeadTimePage
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.supplier_service_level.fakes import NOW, TODAY, FakeSource

REAL_PERMISSION_GATES = True
BASE = "/api/v1/supplier-service-level"


class StubRepository:
    """Empty tables: enough to see a request get past the gates."""

    async def page(self, filters, sort, descending, page, size):
        return [], 0

    async def totals(self, filters):
        return Totals()

    async def data_as_of(self):
        return None

    async def order_groups(self, filters, sort, descending, page, size):
        return [], 0

    async def late_line_keys(self, orders):
        return []

    async def reasons(self, kind, include_inactive=False):
        return []

    async def responsibles(self):
        return []

    async def choices(self, since, until):
        return FilterChoices({}, {})

    async def lead_times(self, co, q, limit, offset):
        return LeadTimePage([], 0)

    async def dashboard_totals(self, filters):
        return OtifTotals()

    async def dashboard_groups(self, filters, dimension, sort, descending, limit, offset):
        return [], 0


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
    with v1.area_service.override(world.areas), v1.user_directory.override(world.directory):
        real = v1.supplier_service_level_service()
        service = SupplierServiceLevelService(
            StubRepository(),
            FakeSource(),
            real.access,
            sync_days=45,
            orders_days=200,
            start_date=date(2026, 9, 1),
            max_range_days=real.max_range_days,
            today=lambda: TODAY,
            clock=lambda: NOW,
        )
        with (
            v1.supplier_service_level_service.override(service),
            TestClient(app) as test_client,
        ):
            yield test_client
    app.dependency_overrides.clear()


def test_permissions_are_open_and_say_what_each_view_allows(client, world) -> None:
    world.caller = world.member(
        "novedades@jdh.com.co", [("novedades-entrega-proveedores", "manage")]
    )

    body = client.get(f"{BASE}/permissions").json()

    assert body["modules"]["novedades-entrega-proveedores"] == {
        "can_read": True,
        "can_manage": True,
    }
    assert body["modules"]["nivel-servicio-proveedores"] == {
        "can_read": False,
        "can_manage": False,
    }
    assert body["can_manage"] is False and body["can_manage_novelties"] is True


def test_someone_without_the_keys_opens_nothing(client, world) -> None:
    world.caller = world.member("otro@jdh.com.co", [("nivel-servicio", "read")])

    assert client.get(f"{BASE}/lines").status_code == 403
    assert client.get(f"{BASE}/orders").status_code == 403
    assert client.get(f"{BASE}/lead-times").status_code == 403


def test_the_novelties_manager_gives_reasons_by_order_but_keeps_nothing_else(client, world) -> None:
    world.caller = world.member(
        "novedades@jdh.com.co", [("novedades-entrega-proveedores", "manage")]
    )

    lines = client.get(f"{BASE}/lines", params={"document": "ODC-35123", "co": "002"})
    orders = client.get(f"{BASE}/orders", params={"since": "2026-12-01", "until": "2026-12-02"})
    assign = client.put(
        f"{BASE}/orders/reason",
        json={"orders": [{"co": "002", "document": "ODC-00035123"}], "reason_id": None},
    )
    reason = client.post(
        f"{BASE}/reasons", json={"kind": "faltante", "name": "X", "responsible": "JDH"}
    )
    correction = client.put(
        f"{BASE}/orders/original",
        json={"co": "002", "document": "ODC-35123", "original": "35000"},
    )
    lead_time = client.put(f"{BASE}/lead-times", json={"co": "1", "nit": "860002130", "days": 3})

    assert lines.status_code == 200 and orders.status_code == 200
    # Past the gate: the order simply has no late line.
    assert assign.status_code == 422
    assert "no tienen líneas incumplidas" in assign.json()["detail"]
    assert reason.status_code == lead_time.status_code == correction.status_code == 403


def test_a_reader_of_the_service_level_cannot_give_reasons(client, world) -> None:
    world.caller = world.member("lector@jdh.com.co", [("nivel-servicio-proveedores", "read")])

    body = client.get(f"{BASE}/lines").json()
    assign = client.put(
        f"{BASE}/lines/reason",
        json={"kind": "incumplimiento", "line_keys": ["x"], "reason_id": None},
    )

    assert body["total"] == 0 and body["kpis"]["lines_ratio"] is None
    assert assign.status_code == 403


def test_the_dashboard_reader_sees_the_dashboard_and_not_the_lines(client, world) -> None:
    world.caller = world.member("gerencia@jdh.com.co", [("tablero-proveedores", "read")])

    board = client.get(f"{BASE}/dashboard")
    table = client.get(
        f"{BASE}/dashboard/breakdown",
        params={"dimension": "supplier_item", "supplier_class": "A", "sort": "otif"},
    )
    options = client.get(f"{BASE}/options")
    reasons = client.get(f"{BASE}/reasons")

    assert board.status_code == 200 and board.json()["kpis"]["otif_ratio"] is None
    assert table.status_code == 200 and table.json()["filters"] == ["supplier", "sku"]
    assert options.status_code == reasons.status_code == 200
    assert client.get(f"{BASE}/lines").status_code == 403
    assert client.get(f"{BASE}/orders").status_code == 403
    permissions = client.get(f"{BASE}/permissions").json()
    assert permissions["modules"]["tablero-proveedores"] == {"can_read": True, "can_manage": False}
