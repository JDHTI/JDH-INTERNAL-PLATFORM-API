"""The products master's own permissions (2026-12-04): the catalog for whoever has the
master; the margins, the increase history, its analysis and the SIESA loads, each by its key.

Comercial's advisors have only the catalog: no costs of the increases and no margins."""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.errors import ForbiddenError
from app.main import create_app
from app.modules.commercial_masters.application.service import CommercialMasterService
from app.modules.commercial_masters.domain.entities import ProductMargins
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.commercial_masters.test_service import Managers, Repo, product

REAL_PERMISSION_GATES = True
BASE = "/api/v1/commercial"
VIEW_KEYS = (
    "productos-margenes",
    "productos-alzas",
    "productos-analisis-alzas",
    "productos-lotes-alzas",
    "productos-cambios-precio",
)


class AllowAll:
    async def allow_sliding_window(self, bucket, limit, window):
        return SimpleNamespace(allowed=True, count=1, retry_after=0)

    async def close(self):
        return None


class Areas:
    """The modules the caller may read, in any area."""

    def __init__(self, modules: set[str]) -> None:
        self.modules = modules

    async def allows(self, principal, area_slug, module, action="read") -> bool:
        return module in self.modules

    async def require_permission(self, principal, area_slug, module, action="read") -> None:
        if module not in self.modules:
            raise ForbiddenError(f"No tienes permiso para consultar {module}")


def _client(modules: set[str]):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    who = Principal(uuid4(), "asesor@jdh.com.co", "Asesor", False)
    app.dependency_overrides[get_current_principal] = lambda: who
    v1 = app.state.container.v1_container
    repo = Repo()
    repo.products["7244"] = product(
        "7244",
        margins=ProductMargins(list=Decimal("0.18"), wholesale=Decimal("0.13")),
        liquor_tax=Decimal(6911),
        liquor_tax_group="0503",
    )
    service = CommercialMasterService(repo, Managers())
    return (
        app,
        repo,
        app.state.container.redis.override(AllowAll()),
        v1.commercial_master_service.override(service),
        v1.area_service.override(Areas(modules)),
    )


@pytest.fixture
def advisor():
    app, repo, *overrides = _client({"maestros", "cotizador"})
    with overrides[0], overrides[1], overrides[2], TestClient(app) as client:
        yield client, repo


@pytest.fixture
def director():
    app, repo, *overrides = _client({"maestros", "cotizador", *VIEW_KEYS})
    with overrides[0], overrides[1], overrides[2], TestClient(app) as client:
        yield client, repo


def test_an_advisor_sees_the_catalog_without_margins(advisor) -> None:
    client, repo = advisor

    response = client.get(
        f"{BASE}/products", params={"has_margin": "true", "has_consumption_tax": "true"}
    )

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["sku"] and item["description"]
    # 7244 has margins and a liquor tax (see _client): they come empty.
    item = next(row for row in response.json()["items"] if row["sku"] == "7244")
    assert {
        key: item[key]
        for key in ("margin_list", "margin_wholesale", "margin_employee", "liquor_tax")
    } == dict.fromkeys(("margin_list", "margin_wholesale", "margin_employee", "liquor_tax"))
    # The margin and liquor tax filters are ignored: they would tell what is hidden.
    assert repo.calls[-1][0] == "products" and repo.calls[-1][-2:] == (None, None)
    single = client.get(f"{BASE}/products/7244").json()
    assert single["margin_list"] is None and single["liquor_tax_group"] is None
    assert client.get(f"{BASE}/permissions").json() == {
        "can_manage": False,
        "can_see_margins": False,
        "can_see_increases": False,
        "can_see_increase_analysis": False,
        "can_see_increase_loads": False,
        "can_see_price_changes": False,
    }


@pytest.mark.parametrize(
    "path",
    [
        "/price-increases",
        "/price-increases/options",
        "/price-increases/analysis",
        "/price-increases/export",
        "/price-increases/siesa-loads",
        f"/price-increases/siesa-loads/{uuid4()}",
        "/products/employee-prices",
        "/products/margins/template",
        "/price-changes",
        "/price-changes/options",
    ],
)
def test_an_advisor_cannot_read_the_increases_nor_the_costs(advisor, path) -> None:
    client, _ = advisor

    assert client.get(f"{BASE}{path}").status_code == 403


def test_a_director_sees_the_margins_and_every_view(director) -> None:
    client, _ = director

    items = {row["sku"]: row for row in client.get(f"{BASE}/products").json()["items"]}
    single = client.get(f"{BASE}/products/7244").json()
    permissions = client.get(f"{BASE}/permissions").json()

    assert float(items["7244"]["margin_list"]) == 0.18
    assert (
        float(items["7244"]["liquor_tax"]) == 6911 and items["7244"]["liquor_tax_group"] == "0503"
    )
    assert float(single["margin_wholesale"]) == 0.13
    assert permissions["can_see_margins"] and permissions["can_see_increases"]
    assert permissions["can_see_increase_analysis"] and permissions["can_see_increase_loads"]
    assert permissions["can_see_price_changes"]
