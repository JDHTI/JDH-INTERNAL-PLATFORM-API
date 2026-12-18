"""«Cambios de precio» (2026-12-15): the increase history for Comercial without a single cost,
with the variation, the status and the optimal prices of each channel."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app.core.config import Environment, Settings
from app.core.errors import InvalidInputError
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.commercial_masters.application.price_changes import PriceChangeService
from app.modules.commercial_masters.domain.price_changes import (
    ChannelMargins,
    Increments,
    PriceChangeOptions,
    change_status,
    optimal_prices,
    price_change,
)
from app.modules.commercial_masters.domain.price_increases import (
    MonthOption,
    PriceIncrease,
    PriceIncreaseFilters,
    PriceIncreasePage,
    PriceIncreaseValues,
    SupplierOption,
    month_range,
    suggested_price,
)
from app.modules.commercial_masters.infrastructure.price_increases_repository import (
    SqlAlchemyPriceIncreaseRepository,
)
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.fakes import FakeAreaRepository, FakeDirectory

REAL_PERMISSION_GATES = True
BASE = "/api/v1/commercial"
INCREMENTS = Increments(general=Decimal("0.004"), wholesale=Decimal("0.002"))
MARGINS = ChannelMargins(
    food_service=Decimal("0.20"), wholesale=Decimal("0.13"), mass_food=Decimal("0.15")
)
# The contract of an item: any other key (a cost above all) is a leak.
ITEM_KEYS = {
    "id",
    "sku",
    "description",
    "supplier_code",
    "supplier_name",
    "category",
    "unit",
    "regional",
    "increased_on",
    "notified_on",
    "variation_pct",
    "status",
    "status_label",
    "is_pending",
    "optimal_prices",
}


def _increase(sku: str = "27914", **values) -> PriceIncrease:
    fields = {
        "increased_on": date(2026, 12, 1),
        "notified_on": date(2026, 11, 20),
        "old_cost": Decimal(1000),
        "new_cost": Decimal(1100),
        "new_cost_with_tax": Decimal(1200),
        "variation_amount": Decimal(100),
        "regional": "ANTIOQUIA",
        **values,
    }
    return PriceIncrease(
        uuid4(),
        PriceIncreaseValues(sku, **fields),
        "compras@jdh.com.co",
        datetime(2026, 12, 1, 8, 0),
        description="Mantequilla",
        supplier_name="Alpina",
        category="LACTEOS",
        supplier_code="P001",
        inventory_unit="UND",
    )


# ------------------------------------------------------------------ domain


def test_the_optimal_price_goes_up_to_the_whole_peso() -> None:
    # ceil(1000 × 1.004 / 0.8) = 1255.
    assert suggested_price(
        Decimal(1000), Decimal("0.20"), Decimal("0.004"), whole_pesos=True
    ) == Decimal(1255)
    # 1001 / 0.8 = 1251.25: up to 1252, never down.
    assert suggested_price(Decimal(1001), Decimal("0.20"), whole_pesos=True) == Decimal(1252)
    # The notice keeps its cents, half up, as before.
    assert suggested_price(Decimal(1001), Decimal("0.20")) == Decimal("1251.25")


def test_each_channel_takes_its_margin_and_its_increment() -> None:
    prices = optimal_prices(_increase().values, MARGINS, INCREMENTS)

    # New cost with the healthy-food tax (1200), as Costos prices its notice.
    assert prices.food_service == Decimal(1506)  # 1200 × 1.004 / 0.80 = 1506
    assert prices.mayoristas == Decimal(1383)  # 1200 × 1.002 / 0.87 = 1382.07
    assert prices.masivo_food == Decimal(1418)  # 1200 × 1.004 / 0.85 = 1417.41
    without_tax = optimal_prices(
        _increase(new_cost_with_tax=None).values, MARGINS, Increments(general=Decimal("0.004"))
    )
    assert without_tax.food_service == Decimal(1381)  # 1100 × 1.004 / 0.8 = 1380.5


def test_no_margin_or_no_new_cost_gives_no_price() -> None:
    partial = ChannelMargins(food_service=Decimal("0.20"))
    prices = optimal_prices(_increase().values, partial, INCREMENTS)
    assert prices.food_service is not None
    assert prices.mayoristas is None and prices.masivo_food is None
    assert optimal_prices(_increase().values, None, INCREMENTS).food_service is None
    no_cost = _increase(new_cost=None, new_cost_with_tax=None)
    assert optimal_prices(no_cost.values, MARGINS, INCREMENTS).food_service is None


def test_the_status_is_the_rows_else_the_sign_of_its_change() -> None:
    assert change_status(_increase(status="bajo").values) == "bajo"
    assert change_status(_increase().values) == "subio"
    assert change_status(_increase(new_cost=Decimal(900), new_cost_with_tax=None).values) == "bajo"
    assert change_status(_increase(new_cost=Decimal(1000)).values) == "estable"
    assert change_status(_increase(old_cost=None, new_cost=None).values) is None


def test_a_price_change_has_no_cost() -> None:
    item = price_change(_increase(), MARGINS, INCREMENTS)

    assert item.variation_pct == Decimal("0.1")
    assert item.status == "subio" and item.status_label == "Subió"
    assert item.unit == "UND" and item.supplier_code == "P001"
    assert item.regional == "ANTIOQUIA" and item.is_pending is True
    assert not [name for name in vars(item) if "cost" in name or "amount" in name]


def test_a_month_is_its_first_day_to_the_next_months() -> None:
    assert month_range("2026-12") == (date(2026, 12, 1), date(2027, 1, 1))
    assert month_range("2026-02") == (date(2026, 2, 1), date(2026, 3, 1))
    with pytest.raises(ValueError):
        month_range("2026-13")


# ------------------------------------------------------------------ service


class FakeRows:
    def __init__(self, items=()) -> None:
        self.items = tuple(items)
        self.filters: PriceIncreaseFilters | None = None
        self.option_filters: PriceIncreaseFilters | None = None

    async def page(self, filters, page, size):
        self.filters = filters
        counts = {"subio": 3, "bajo": 1, "estable": 0, "pendientes": 2}
        return PriceIncreasePage(self.items, 4, page, size, counts)

    async def channel_margins(self, skus):
        return {sku: MARGINS for sku in skus if sku != "sin-maestro"}

    async def change_options(self, filters):
        self.option_filters = filters
        return PriceChangeOptions(
            suppliers=(SupplierOption("P001", "Alpina", 2),),
            categories=("LACTEOS",),
            months=(MonthOption("2026-12", 3, 2),),
        )


class FakeIncrements:
    async def general_increment(self) -> Decimal:
        return INCREMENTS.general

    async def wholesale_increment(self) -> Decimal:
        return INCREMENTS.wholesale


def _service(rows: FakeRows) -> PriceChangeService:
    return PriceChangeService(rows, FakeIncrements())


def test_the_filters_drop_blanks_and_check_status_and_month() -> None:
    filters = PriceChangeService.filters(
        q=" mante ", supplier="P001", category="LACTEOS", month="2026-12", status=""
    )
    assert filters == PriceIncreaseFilters(
        q="mante", supplier="P001", category="LACTEOS", month="2026-12"
    )
    assert PriceChangeService.filters(pending=True).pending is True
    assert PriceChangeService.filters(pending=False).pending is None
    assert PriceChangeService.filters(status="bajo").status == "bajo"
    with pytest.raises(InvalidInputError):
        PriceChangeService.filters(status="otro")
    with pytest.raises(InvalidInputError):
        PriceChangeService.filters(month="12-2026")


async def test_a_page_of_price_changes_with_the_counts_of_the_filter() -> None:
    rows = FakeRows([_increase(), _increase("sin-maestro", status="estable")])
    service = _service(rows)
    filters = PriceChangeService.filters(month="2026-12", pending=True)

    page = await service.page(filters, 1, 50)

    assert rows.filters == filters
    assert page.total == 4 and page.counts == {"subio": 3, "bajo": 1, "estable": 0, "pendientes": 2}
    first, second = page.items
    assert first.optimal_prices.food_service == Decimal(1506)
    # A reference the master does not have: no margins, no optimal price.
    assert second.optimal_prices.food_service is None and second.status == "estable"
    with pytest.raises(InvalidInputError):
        await service.page(filters, 1, 101)
    with pytest.raises(InvalidInputError):
        await service.page(filters, 0, 10)


async def test_the_options_take_the_filters() -> None:
    rows = FakeRows()
    filters = PriceChangeService.filters(supplier="P001", category="LACTEOS")

    options = await _service(rows).options(filters)

    assert rows.option_filters == filters
    assert options.suppliers[0].code == "P001" and options.months[0].month == "2026-12"


# ------------------------------------------------------------------ SQL


class _Result:
    def __init__(self, one=None) -> None:
        self._one = one

    def all(self):
        return []

    def one(self):
        return self._one


class _Session:
    def __init__(self, statements: list) -> None:
        self.statements = statements

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    async def execute(self, statement):
        self.statements.append(statement)
        return _Result((0, 0, 0, 0, 0))

    async def scalars(self, statement):
        self.statements.append(statement)
        return _Result()


class _Database:
    def __init__(self) -> None:
        self.statements: list = []

    def session_factory(self) -> _Session:
        return _Session(self.statements)


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


async def test_the_category_and_month_filter_the_history() -> None:
    database = _Database()
    repository = SqlAlchemyPriceIncreaseRepository(database)  # type: ignore[arg-type]

    await repository.page(PriceIncreaseFilters(category="LACTEOS", month="2026-12"), 1, 50)

    counting, listing = (_sql(statement) for statement in database.statements)
    for sql in (counting, listing):
        assert "products.category = " in sql
        # A range on the date, so its index is used.
        assert "price_increases.increased_on >= " in sql
        assert "price_increases.increased_on < " in sql


async def test_each_option_list_drops_only_its_own_filter() -> None:
    database = _Database()
    repository = SqlAlchemyPriceIncreaseRepository(database)  # type: ignore[arg-type]
    filters = PriceIncreaseFilters(supplier="P001", category="LACTEOS", month="2026-12")

    await repository.change_options(filters)

    suppliers, categories, months = (_sql(statement) for statement in database.statements)
    by_supplier = "products.commercial_supplier_code = "
    by_category = "products.category = "
    by_month = "price_increases.increased_on < "
    assert by_supplier not in suppliers and by_category in suppliers and by_month in suppliers
    assert by_supplier in categories and by_category not in categories and by_month in categories
    assert by_supplier in months and by_category in months and by_month not in months


# ------------------------------------------------------------------ http, real gates


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.repository = FakeAreaRepository()
        self.areas = AreaService(self.repository, self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        self.caller = self.admin
        asyncio.run(
            self.areas.create_area(
                CreateAreaCommand(slug="comercial", name="Comercial"), self.admin
            )
        )

    def member(self, email: str, grants: list[tuple[str, str]]):
        person = self.directory.sign_in(email)
        role = asyncio.run(self.areas.create_role("comercial", f"Rol {email}", self.admin))
        asyncio.run(self.areas.set_role_permissions("comercial", role.id, grants, self.admin))
        asyncio.run(self.areas.add_member("comercial", email, role.id, self.admin))
        return person, role


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def rows() -> FakeRows:
    return FakeRows([_increase()])


@pytest.fixture
def client(world, rows):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.price_change_service.override(_service(rows)),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_a_director_reads_the_price_changes_without_costs(client, world, rows) -> None:
    world.caller, _ = world.member("director@jdh.com.co", [("productos-cambios-precio", "read")])

    response = client.get(
        f"{BASE}/price-changes",
        params={"q": "mante", "month": "2026-12", "status": "", "pending": "true"},
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "page", "size", "counts"}
    item = body["items"][0]
    assert set(item) == ITEM_KEYS
    assert set(item["optimal_prices"]) == {"food_service", "mayoristas", "masivo_food"}
    assert not [key for key in item if "cost" in key or "amount" in key]
    assert (
        item["status_label"] == "Subió" and Decimal(item["optimal_prices"]["food_service"]) == 1506
    )
    assert body["counts"] == {"subio": 3, "bajo": 1, "estable": 0, "pendientes": 2}
    assert rows.filters.month == "2026-12" and rows.filters.pending is True
    assert rows.filters.status is None

    options = client.get(f"{BASE}/price-changes/options", params={"supplier": "P001"})
    assert options.status_code == 200
    assert options.json() == {
        "suppliers": [{"code": "P001", "name": "Alpina", "references": 2}],
        "categories": ["LACTEOS"],
        "months": [{"month": "2026-12", "changes": 3, "references": 2}],
    }
    assert rows.option_filters.supplier == "P001"
    assert client.get(f"{BASE}/price-changes", params={"month": "2026-13"}).status_code == 422
    assert client.get(f"{BASE}/price-changes", params={"size": 101}).status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/price-increases",
        "/price-increases/options",
        "/price-increases/analysis",
        "/price-increases/export",
        "/price-increases/siesa-loads",
        f"/price-increases/siesa-loads/{uuid4()}",
    ],
)
def test_the_same_director_cannot_read_the_increase_costs(client, world, path) -> None:
    world.caller, role = world.member("director@jdh.com.co", [("productos-cambios-precio", "read")])
    # A grant stored before 2026-12-15 counts for nothing: the catalog excludes Comercial.
    world.repository.permissions[role.id]["productos-alzas"] = "read"
    world.repository.permissions[role.id]["productos-analisis-alzas"] = "read"
    world.repository.permissions[role.id]["productos-lotes-alzas"] = "read"

    assert client.get(f"{BASE}{path}").status_code == 403


def test_every_member_of_comercial_reads_the_price_changes(client, world) -> None:
    """2026-12-18: the advisors too, without the key granted to their role."""

    world.caller, _ = world.member("asesor@jdh.com.co", [("cotizador", "manage")])

    assert client.get(f"{BASE}/price-changes").status_code == 200
    assert client.get(f"{BASE}/price-changes/options").status_code == 200


def test_someone_outside_comercial_cannot_read_the_price_changes(client, world) -> None:
    world.caller = world.directory.sign_in("externo@jdh.com.co")

    assert client.get(f"{BASE}/price-changes").status_code == 403
