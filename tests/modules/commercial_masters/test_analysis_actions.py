"""From the analysis of the history (2026-12-09): the increase notice of the picked references,
with or without the quoter's 0,4 %, and their SIESA load."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.errors import ForbiddenError, InvalidInputError
from app.main import create_app
from app.modules.commercial_masters.application.price_increases import (
    AnalysisSelection,
    PriceIncreaseService,
)
from app.modules.commercial_masters.application.siesa_loads import SiesaLoadService
from app.modules.commercial_masters.domain.increase_notice import (
    latest_by_regional,
    notice_price,
    row_change,
    row_label,
)
from app.modules.commercial_masters.domain.price_increase_analysis import AnalysisRow
from app.modules.commercial_masters.domain.price_increases import (
    ExportRow,
    PriceIncrease,
    PriceIncreaseValues,
    suggested_price,
)
from app.modules.commercial_masters.infrastructure.increase_notice_file import HEADERS, SHEET
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.commercial_masters.test_http import AllowAll
from tests.modules.commercial_masters.test_siesa_loads import FakeLoads, FakeQuotations
from tests.modules.supplier_supports.conftest import FakeManagers, person

D = Decimal
MANAGER = "costos@jdh.com.co"
TODAY = date(2026, 12, 9)
NOW = datetime(2026, 12, 9, 15, tzinfo=UTC)
BASE = "/api/v1/commercial/price-increases/analysis"
SUPPLIERS = {"1": ("50", "ASCENDER S.A."), "2": ("399", "UNILEVER"), "3": ("50", "ASCENDER S.A.")}


def increase(
    sku: str,
    day: date,
    *,
    old: str = "1000",
    new: str = "1100",
    regional: str | None = None,
    loaded: date | None = None,
    price: str | None = None,
    status: str | None = "subio",
) -> PriceIncrease:
    return PriceIncrease(
        uuid4(),
        PriceIncreaseValues(
            sku,
            increased_on=day,
            notified_on=date(2026, 11, 1),
            system_updated_on=loaded,
            regional=regional,
            old_cost=D(old),
            new_cost=D(new),
            status=status,
            price=None if price is None else D(price),
        ),
        MANAGER,
        NOW,
        description=f"Producto {sku}",
        supplier_name=SUPPLIERS.get(sku, (None, None))[1],
    )


class FakeHistory:
    """The history's repository port for the analysis and the loads."""

    def __init__(self, *items: PriceIncrease) -> None:
        self.items = {item.id: item for item in items}
        self.filters: list = []

    def _chosen(self, filters):
        return [
            item
            for item in self.items.values()
            if (not filters.skus or item.values.sku in filters.skus)
            and (filters.pending is not True or item.values.system_updated_on is None)
        ]

    async def ids_for(self, filters, limit):
        self.filters.append(filters)
        return [item.id for item in self._chosen(filters)][:limit]

    async def by_ids(self, ids):
        return [self.items[i] for i in ids if i in self.items]

    async def export_rows(self, filters):
        self.filters.append(filters)
        return [
            ExportRow(
                item.values,
                SUPPLIERS.get(item.values.sku, (None, None))[0],
                item.supplier_name,
                description=item.description,
            )
            for item in self._chosen(filters)
        ]

    async def list_margins(self, skus):
        return {sku: D("0.2") for sku in skus if sku != "3"}

    async def version(self):
        return len(self.items), NOW

    async def analysis_rows(self):
        return [
            AnalysisRow(
                item.values.sku,
                item.values.increased_on,
                item.values.notified_on,
                item.values.status,
                None,
                item.values.old_cost,
                None,
                item.values.new_cost,
                None,
                item.values.system_updated_on is None,
                supplier_code=SUPPLIERS.get(item.values.sku, (None, None))[0],
                regional=item.values.regional,
            )
            for item in self.items.values()
        ]


class FakeIncrement:
    async def general_increment(self) -> Decimal:
        return D("0.004")


def world(*items):
    history = FakeHistory(*items)
    increases = PriceIncreaseService(
        repository=history,
        managers=FakeManagers([MANAGER]),
        today=lambda: TODAY,
        increment=FakeIncrement(),
    )
    loads = SiesaLoadService(
        FakeLoads(history), increases, FakeQuotations(), today=lambda: TODAY, clock=lambda: NOW
    )
    return increases, loads, history


def sheet_rows(content: bytes) -> list[list]:
    sheet = openpyxl.load_workbook(io.BytesIO(content))[SHEET]
    assert [cell.value for cell in sheet[1]] == list(HEADERS)
    return [[cell.value for cell in row] for row in sheet.iter_rows(min_row=2)]


# ------------------------------------------------------------------ rules


def test_the_suggested_price_with_and_without_the_increment() -> None:
    assert suggested_price(D("8700"), D("0.13")) == D("10000.00")
    # 8 700 × 1,004 / 0,87.
    assert suggested_price(D("8700"), D("0.13"), D("0.004")) == D("10040.00")
    assert suggested_price(None, D("0.13")) is None
    assert suggested_price(D("8700"), D("18")) is None


def test_of_each_reference_and_regional_its_latest_increase_of_the_period() -> None:
    rows = [
        ExportRow(item.values, *SUPPLIERS[item.values.sku])
        for item in (
            increase("1", date(2026, 3, 1)),
            increase("1", date(2026, 6, 1), new="1200"),
            increase("1", date(2026, 6, 1), regional="ANTIOQUIA", new="1300"),
            increase("1", date(2027, 1, 1)),
            increase("2", date(2025, 1, 1)),
        )
    ]

    chosen = latest_by_regional(rows, date(2026, 1, 1), date(2026, 12, 31))

    assert [(row.values.sku, row.values.regional, row.values.new_cost) for row in chosen] == [
        ("1", None, D("1200")),
        ("1", "ANTIOQUIA", D("1300")),
    ]


def test_the_price_change_and_label_of_a_row() -> None:
    kept = increase("1", TODAY, price="1500").values
    typed = increase("1", TODAY, new="900", status=None).values

    assert notice_price(kept, {"1": D("0.2")}, None) == D("1500")
    # The workbook row has no price: its new cost at the master's «Lista 1» margin.
    assert notice_price(typed, {"1": D("0.2")}, None) == D("1125.00")
    # With the increment the price is worked out again: 1 100 × 1,004 / 0,8.
    assert notice_price(kept, {"1": D("0.2")}, D("0.004")) == D("1380.50")
    assert row_change(typed) == D("-0.1") and row_label(typed) == "BAJO"
    assert row_label(kept) == "SUBIO"


# ------------------------------------------------------------------ service


async def test_the_notice_of_the_picked_references_with_the_increment() -> None:
    first = increase("1", date(2026, 11, 20), loaded=date(2026, 11, 25))
    second = increase("2", date(2026, 12, 1))
    third = increase("3", date(2026, 12, 2))
    increases, _, _ = world(first, second, third)

    plain = await increases.analysis_notice(AnalysisSelection(skus=("1", "2", "9")))
    raised = await increases.analysis_notice(AnalysisSelection(skus=("1", "2")), add_increment=True)

    assert plain.name == "Comunicado Alza de precios proveedor 09-12-2026.xlsx"
    assert (plain.rows, plain.pending, plain.increment) == (2, 1, None)
    rows = sheet_rows(plain.content)
    assert [row[3] for row in rows] == ["1", "2"]
    assert rows[0][2] == "Cargada en SIESA" and rows[1][2] == "Pendiente de cargue"
    assert rows[0][4] == "50 - ASCENDER S.A." and rows[0][7] == "SUBIO"
    # 1 100 / 0,8 and, with the quoter's 0,4 %, 1 100 × 1,004 / 0,8.
    assert rows[0][8] == 1375 and sheet_rows(raised.content)[0][8] == pytest.approx(1380.5)
    assert raised.increment == D("0.004")


async def test_every_reference_of_the_analysis_filters() -> None:
    items = (increase("1", date(2026, 11, 20)), increase("2", date(2026, 11, 21), new="900"))
    increases, _, _ = world(*items)

    picked = await increases.picked_references(
        AnalysisSelection(all=True, period="12m", movement="subio")
    )
    supplier = await increases.picked_references(AnalysisSelection(all=True, supplier="399"))

    assert picked.skus == ("1",) and picked.until is None
    assert supplier.skus == ("2",)
    with pytest.raises(InvalidInputError, match="al menos"):
        await increases.picked_references(AnalysisSelection(skus=(" ",)))
    with pytest.raises(InvalidInputError, match="Movimiento"):
        await increases.picked_references(AnalysisSelection(all=True, movement="x"))
    with pytest.raises(InvalidInputError, match="no tienen alzas"):
        await increases.analysis_notice(AnalysisSelection(skus=("1",), since=date(2027, 1, 1)))


async def test_the_siesa_load_of_the_picked_references() -> None:
    first = increase("1", date(2026, 12, 1))
    other = increase("2", date(2026, 12, 1))
    loaded = increase("3", date(2026, 12, 1), loaded=date(2026, 12, 2))
    _, loads, history = world(first, other, loaded)

    preview = await loads.from_analysis(
        person(MANAGER), AnalysisSelection(skus=("1", "3")), apply=False
    )

    assert [row.sku for row in preview.plan.rows] == ["1"]
    assert history.filters[-1].skus == ("1", "3") and history.filters[-1].pending is True
    with pytest.raises(ForbiddenError):
        await loads.from_analysis(
            person("lector@jdh.com.co"), AnalysisSelection(skus=("1",)), apply=False
        )
    with pytest.raises(InvalidInputError, match="al menos un alza"):
        await loads.from_analysis(person(MANAGER), AnalysisSelection(skus=("3",)), apply=False)


# ------------------------------------------------------------------ http


def test_the_analysis_routes() -> None:
    first = increase("1", date(2026, 12, 1))
    increases, loads, _ = world(first, increase("2", date(2026, 12, 1)))
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        uuid4(), MANAGER, "Costos", False
    )
    v1 = app.state.container.v1_container
    with (
        app.state.container.redis.override(AllowAll()),
        v1.siesa_load_service.override(loads),
        v1.price_increase_service.override(increases),
        TestClient(app) as client,
    ):
        notice = client.post(f"{BASE}/notice", json={"skus": ["1"], "add_cost_increment": True})
        assert notice.status_code == 200, notice.text
        assert notice.headers["x-notice-rows"] == "1"
        assert notice.headers["x-notice-pending"] == "1"
        assert notice.headers["x-notice-increment"] == "0.004"
        assert "Comunicado" in notice.headers["content-disposition"]

        preview = client.post(f"{BASE}/siesa-loads", json={"all": True, "filters": {}})
        assert preview.status_code == 200, preview.text
        assert [row["sku"] for row in preview.json()["rows"]] == ["1", "2"]
        stored = client.post(f"{BASE}/siesa-loads", params={"apply": "true"}, json={"skus": ["2"]})
        assert stored.json()["applied"] is True and stored.json()["load"]["row_count"] == 1
        assert client.post(f"{BASE}/notice", json={"skus": []}).status_code == 422
