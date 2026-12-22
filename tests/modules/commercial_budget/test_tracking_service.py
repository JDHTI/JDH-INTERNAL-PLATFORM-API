"""The service of Seguimiento de ventas: who sees what, the levels, the filters and the close."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.commercial_budget.application.service import BudgetService
from app.modules.commercial_budget.application.tracking import TrackingService
from app.modules.commercial_budget.domain.entities import NO_REP
from app.modules.commercial_budget.domain.tracking import (
    FROZEN,
    PICTURE,
    TODAY,
    FieldValue,
    LevelRow,
    Measures,
)
from tests.modules.commercial_budget.fakes import (
    FakeRepository,
    FakeWarehouse,
    Policy,
    Scopes,
    rep,
    sold,
)
from tests.modules.fakes import principal

D = Decimal
BI = principal("bi@jdh.com.co")
COORDINATOR = principal("coordinador@jdh.com.co")
UNLINKED = principal("sin.codigo@jdh.com.co")
OUTSIDER = principal("otro@jdh.com.co")
LEADER = principal("lider@jdh.com.co")
REPS = [
    rep("101", "Ana"),
    rep("102", "Luis", team="Zona 1", regional="CENTRO"),
    rep("103", "Eva", team=None),
]
PERIOD = "2026-09"


class FakeSource:
    def __init__(self) -> None:
        self.frozen: set[str] = set()
        self.queries: list = []
        self.asked: list[dict] = []
        self.rows = 3

    async def level(self, query, field, **options):
        self.queries.append(query)
        self.asked.append({"field": field, **options})
        return [LevelRow(str(i), f"Fila {i}", Measures(D(i))) for i in range(self.rows)]

    async def first_page(self, query, field, **options):
        return await self.level(query, field, **options), Measures(D(99))

    async def total(self, query):
        self.queries.append(query)
        return Measures(D(99))

    async def values(self, query, field, search, limit):
        self.queries.append(query)
        self.asked.append({"field": field, "search": search, "limit": limit})
        return [FieldValue("900", "Hotel", D(1))]

    async def is_frozen(self, period):
        return period in self.frozen


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
async def service(source) -> TrackingService:
    repository = FakeRepository()
    for customer, code in (("c1", "101"), ("c2", "102"), ("c3", "103")):
        repository.assign(customer, code)
    budget = BudgetService(
        repository,
        FakeWarehouse(
            {
                PERIOD: [sold(f"c{i}", str(100 * i), "50") for i in range(1, 5)],
                "2025-09": [sold("c1", "80", "60")],
            },
            REPS,
        ),
        Policy(managers={BI.email}),
        Policy(managers={LEADER.email}),
        Scopes({COORDINATOR.email: ("102",), UNLINKED.email: ()}),
        start_period="2026-01",
        backfill_months=20,
        today=lambda: date(2026, 10, 5),
    )
    await budget.refresh()
    readers = Policy(readers={BI.email, COORDINATOR.email, UNLINKED.email})
    return TrackingService(budget, source, readers)


def _codes(query) -> set[str]:
    return {item.code for item in query.reps}


async def test_reading_needs_the_modules_permission(service) -> None:
    assert (await service.permissions(OUTSIDER)).can_read is False
    assert (await service.permissions(COORDINATOR)).scope == "team"
    for call in (
        service.periods(OUTSIDER),
        service.summary(OUTSIDER, PERIOD),
        service.query(OUTSIDER, PERIOD, ["cliente"]),
        service.options(OUTSIDER, PERIOD, "cliente"),
    ):
        with pytest.raises(ForbiddenError):
            await call


async def test_the_budgets_own_permission_is_not_needed(service) -> None:
    # The coordinator does not have ``presupuesto-comercial``.
    assert (await service.periods(COORDINATOR))[1].period.period == "2026-10"
    assert (await service.summary(COORDINATOR, PERIOD)).board.totals.current.net == D(200)


async def test_everyone_reads_only_the_reps_of_their_scope(service, source) -> None:
    await service.query(BI, PERIOD, ["cliente"])
    assert _codes(source.queries[-1]) == {"101", "102", "103", NO_REP}
    await service.query(COORDINATOR, PERIOD, ["cliente"], filters={"vendedor": ["101", "102"]})
    assert _codes(source.queries[-1]) == {"102"}
    await service.options(COORDINATOR, PERIOD, "cliente")
    assert _codes(source.queries[-1]) == {"102"}
    await service.query(UNLINKED, PERIOD, ["cliente"])
    assert _codes(source.queries[-1]) == set()


async def test_the_next_level_reads_under_its_path(service, source) -> None:
    levels = ["proveedor", "equipo", "producto"]

    first = await service.query(BI, PERIOD, levels, filters={"canal": ["HOTELES", "BARES"]})
    assert first.level == "proveedor" and first.total == Measures(D(99))
    third = await service.query(
        BI, PERIOD, levels, path=["s1", "Zona 1"], filters={"canal": ["HOTELES"]}, sort="margin",
        descending=False,
    )  # fmt: skip

    assert third.level == "producto" and source.asked[-1]["field"] == "producto"
    assert source.asked[-1]["sort"] == "margin" and source.asked[-1]["descending"] is False
    query = source.queries[-1]
    # The team is answered by the reps; the supplier goes to the sales.
    assert _codes(query) == {"102"}
    assert query.filters == {"canal": ("HOTELES",), "proveedor": ("s1",)}
    # Its parent's row already has the total.
    assert third.total is None


async def test_a_blank_value_is_without_data(service, source) -> None:
    await service.query(BI, PERIOD, ["cliente"], filters={"equipo": [""]})

    assert _codes(source.queries[-1]) == {"103", NO_REP}


async def test_a_path_out_of_its_own_filter_answers_nothing(service, source) -> None:
    await service.query(
        BI, PERIOD, ["proveedor", "producto"], path=["s2"], filters={"proveedor": ["s1"]}
    )

    assert source.queries[-1].filters == {"proveedor": ()}


async def test_without_levels_only_the_total(service, source) -> None:
    found = await service.query(BI, PERIOD, [])

    assert found.level is None and found.rows == [] and found.total == Measures(D(99))
    assert source.asked == []


async def test_pages(service, source) -> None:
    found = await service.query(BI, PERIOD, ["cliente"], limit=2)
    # One more than the page tells there is another.
    assert source.asked[-1]["limit"] == 3
    assert len(found.rows) == 2 and found.has_more
    last = await service.query(BI, PERIOD, ["cliente"], limit=3, offset=3)
    assert not last.has_more and last.total is None


@pytest.mark.parametrize(
    "options, message",
    [
        ({"levels": ["cliente", "sucursal", "canal", "marca"]}, "hasta 3 niveles"),
        ({"levels": ["cliente", "cliente"]}, "repite"),
        ({"levels": ["precio"]}, "Campo desconocido"),
        ({"levels": ["cliente"], "filters": {"precio": ["1"]}}, "Campo desconocido"),
        ({"levels": ["cliente"], "path": ["900"]}, "ruta"),
        ({"levels": ["cliente"], "sort": "precio"}, "Orden desconocido"),
        ({"levels": ["cliente"], "limit": 201}, "200"),
    ],
)
async def test_a_wrong_question_says_why(service, options, message) -> None:
    with pytest.raises(InvalidInputError, match=message):
        await service.query(BI, PERIOD, **options)


async def test_the_options_leave_out_their_own_filter(service, source) -> None:
    found = await service.options(
        BI, PERIOD, "cliente", search="hot", filters={"cliente": ["901"], "canal": ["HOTELES"]}
    )

    assert found[0].label == "Hotel" and source.asked[-1]["search"] == "hot"
    assert source.queries[-1].filters == {"canal": ("HOTELES",)}
    await service.options(BI, PERIOD, "equipo", filters={"equipo": ["Zona 1"]})
    assert len(_codes(source.queries[-1])) == 4


async def test_the_cards_follow_the_reps_filters(service) -> None:
    await service.budget.update_budgets(
        BI, PERIOD, [{"salesperson_code": code, "budget_sales": 500} for code in ("101", "102")]
    )

    everyone = await service.summary(BI, PERIOD)
    one = await service.summary(BI, PERIOD, teams=["Zona 1"])

    assert everyone.board.totals.current.net == D(1000)
    assert everyone.board.totals.budget_sales == D(1000)
    assert one.board.totals.current.net == D(200) and one.board.totals.budget_sales == D(500)
    assert everyone.missing_months == [] and not everyone.comparisons_today
    # «(sin dato)»: Eva, without a team, and the unassigned, as in the table.
    blank = await service.summary(BI, PERIOD, teams=[""])
    assert blank.board.totals.current.net == D(700)
    both = await service.summary(BI, PERIOD, teams=["Zona 1", ""])
    assert both.board.totals.current.net == D(900)


async def test_a_closed_month_reads_its_own_assignment(service, source) -> None:
    await service.query(BI, PERIOD, ["cliente"])
    assert source.queries[-1].assignment == TODAY
    await service.budget.close(LEADER, PERIOD)

    # Closed before this module: the budget's picture, and today's rep for its comparisons.
    before = await service.query(BI, PERIOD, ["cliente"])
    assert source.queries[-1].assignment == PICTURE and before.comparisons_today
    source.frozen.add(PERIOD)
    after = await service.query(BI, PERIOD, ["cliente"])
    assert source.queries[-1].assignment == FROZEN and not after.comparisons_today


async def test_the_months_without_detail_are_told(service) -> None:
    loads = service.budget.repository.load_by_month
    loads["2026-07"] = replace(loads["2026-07"], detail_lines=None)

    assert (await service.query(BI, PERIOD, ["cliente"])).missing_months == ["2026-07"]
    assert (await service.summary(BI, PERIOD)).missing_months == ["2026-07"]
    # Next month has not begun: it is not missing.
    assert (await service.summary(BI, "2026-11")).missing_months == []
