"""Reglas de negocio over HTTP with the real permission gates (2026-12-15)."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.business_rules.application.service import BusinessRulesService
from app.modules.business_rules.domain.values import RuleValues
from app.modules.business_rules.infrastructure.files import FolderDocuments
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.fakes import FakeAreaRepository, FakeDirectory

REAL_PERMISSION_GATES = True
BASE = "/api/v1/business-rules"

FIRST = """---
titulo: Validador de pedidos
resumen: Cuándo se libera un pedido.
modulos: [validador-pedidos]
orden: 70
---

## Umbral {#umbral-validador}

- **Qué hace:** cambia {{parametro:umbral_variacion_listas}}.
- **Dónde aplica:** Validador de pedidos.
- **Desde:** Sin fecha registrada.
"""
SECOND = FIRST.replace("Validador de pedidos", "Costos").replace("orden: 70", "orden: 10")
SECOND = SECOND.replace("umbral-validador", "costo-efectivo").replace("Umbral", "Costo")


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.areas = AreaService(FakeAreaRepository(), self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        self.caller = self.admin
        asyncio.run(self.areas.create_area(CreateAreaCommand(slug="bi", name="BI"), self.admin))

    def member(self, email: str, grants: list[tuple[str, str]]):
        person = self.directory.sign_in(email)
        role = asyncio.run(self.areas.create_role("bi", f"Rol {email}", self.admin))
        asyncio.run(self.areas.set_role_permissions("bi", role.id, grants, self.admin))
        asyncio.run(self.areas.add_member("bi", email, role.id, self.admin))
        return person


class Values:
    def __init__(self, live: bool = True) -> None:
        self.live = live

    async def values(self) -> RuleValues:
        return RuleValues({"umbral_variacion_listas": Decimal("0.01")}, (), (), self.live)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "validador-pedidos.md").write_text(FIRST, encoding="utf-8")
    (tmp_path / "costos-y-margenes.md").write_text(SECOND, encoding="utf-8")
    (tmp_path / "notas.txt").write_text("no es un documento", encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(world, folder):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    service = BusinessRulesService(FolderDocuments(folder), Values())
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.business_rules_service.override(service),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_the_list_brings_titles_and_rules_in_order(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("reglas-negocio", "read")])

    response = client.get(BASE)

    assert response.status_code == 200
    assert response.json() == [
        {
            "slug": "costos-y-margenes",
            "titulo": "Costos",
            "resumen": "Cuándo se libera un pedido.",
            "modulos": ["validador-pedidos"],
            "reglas": [{"id": "costo-efectivo", "titulo": "Costo"}],
        },
        {
            "slug": "validador-pedidos",
            "titulo": "Validador de pedidos",
            "resumen": "Cuándo se libera un pedido.",
            "modulos": ["validador-pedidos"],
            "reglas": [{"id": "umbral-validador", "titulo": "Umbral"}],
        },
    ]


def test_a_document_comes_rendered_without_front_matter(client, world) -> None:
    world.caller = world.member("bi@jdh.com.co", [("reglas-negocio", "read")])

    body = client.get(f"{BASE}/validador-pedidos").json()

    assert body["valores_vigentes"] is True
    assert "titulo:" not in body["markdown"]
    assert "cambia 1 %." in body["markdown"]
    assert body["reglas"] == [{"id": "umbral-validador", "titulo": "Umbral"}]


@pytest.mark.parametrize("slug", ["nada", "..%2Fsecret", "Validador-Pedidos"])
def test_an_unknown_or_strange_slug_is_404(client, world, slug) -> None:
    world.caller = world.member("bi@jdh.com.co", [("reglas-negocio", "read")])

    assert client.get(f"{BASE}/{slug}").status_code == 404


def test_without_the_module_it_is_403(client, world) -> None:
    world.caller = world.member("otro@jdh.com.co", [("cotizador", "read")])

    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/validador-pedidos").status_code == 403
