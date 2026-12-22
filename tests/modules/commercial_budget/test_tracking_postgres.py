"""Opt-in: Seguimiento de ventas grouped in PostgreSQL, migrated to head (0136).

Runs with ``COMMERCIAL_BUDGET_TEST_DATABASE_URL`` (never the shared database).
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, text

from app.infrastructure.database import Database
from app.modules.commercial_budget.domain import rules
from app.modules.commercial_budget.domain.entities import NO_REP, SaleLine
from app.modules.commercial_budget.domain.tracking import (
    FIELDS,
    FROZEN,
    PICTURE,
    SORTS,
    TODAY,
    LineQuery,
    Measures,
    TrackedRep,
)
from app.modules.commercial_budget.infrastructure.repository import SqlAlchemyBudgetRepository
from app.modules.commercial_budget.infrastructure.tracking_source import SqlTrackingSource
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    CustomerModel,
    ProductModel,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("COMMERCIAL_BUDGET_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

D = Decimal
NOW = datetime(2003, 4, 2, tzinfo=UTC)
PERIOD, LAST_YEAR = "2003-03", "2002-03"
BEFORE = ("2002-12", "2003-01", "2003-02")
MONTHS = (PERIOD, LAST_YEAR, *BEFORE)
ANA = TrackedRep("trk-1", "Ana", "Senior", "ANTIOQUIA")
LUIS = TrackedRep("trk-2", "Luis", None, "CENTRO")
NOBODY = TrackedRep(NO_REP, "Sin vendedor asignado")
EVERYONE = (ANA, LUIS, NOBODY)


def _line(customer: str, sku: str, net: str, co: str = "001") -> SaleLine:
    return SaleLine(customer, sku, co, D(net), D(net) * D("0.8"), D(2), 1)


# c1 and c2 are two branches of the NIT 900 (Ana); c3 is Luis's; «trk-gone» left the master.
SALES = {
    PERIOD: [
        _line("trk-c1", "trk-a", "100"),
        _line("trk-c1", "trk-a", "50", "003"),
        _line("trk-c1", "trk-b", "30"),
        _line("trk-c2", "trk-a", "20"),
        _line("trk-c2", "trk-c", "-5"),
        _line("trk-c3", "trk-c", "70", "003"),
        _line("trk-gone", "trk-zz", "9"),
        _line("trk-c3", "", "1"),
    ],
    LAST_YEAR: [_line("trk-c1", "trk-a", "90"), _line("trk-c2", "trk-b", "40")],
    BEFORE[0]: [_line("trk-c1", "trk-a", "60")],
    BEFORE[1]: [],
    BEFORE[2]: [_line("trk-c1", "trk-a", "30"), _line("trk-c3", "trk-b", "10")],
}


async def _clean(session) -> None:
    await session.execute(delete(CustomerModel).where(CustomerModel.cliente_key.like("trk-%")))
    await session.execute(delete(ProductModel).where(ProductModel.sku.like("trk-%")))
    await session.execute(
        delete(CommercialSupplierModel).where(CommercialSupplierModel.code.like("trk-%"))
    )
    for table in (
        "sales_month_lines",
        "sales_month_customers",
        "collection_month_customers",
        "sales_month_loads",
        "sales_tracking_assignments",
        "sales_budget_snapshot_customers",
    ):
        await session.execute(
            text(f"delete from {table} where period = any(:months)"), {"months": list(MONTHS)}
        )


@pytest.fixture
async def database():
    database = Database(os.environ["COMMERCIAL_BUDGET_TEST_DATABASE_URL"])
    customers = [
        ("trk-c1", "900", "001", "Hotel Uno", "Sede Norte", "HOTELES", "trk-1"),
        ("trk-c2", "900", "002", "Hotel Uno", "Sede Sur", "HOTELES", "trk-1 "),
        ("trk-c3", "901", "001", "Bar 100% Dos", "Bar Dos", None, "trk-2"),
    ]
    products = [
        ("trk-a", "Mantequilla", "trk-s1", "LACTEOS"),
        ("trk-b", "Queso", "trk-s1", "LACTEOS"),
        ("trk-c", "Vaso", "trk-s2", None),
    ]
    async with database.session_factory() as session, session.begin():
        await _clean(session)
        session.add_all(
            CustomerModel(
                id=uuid4(),
                cliente_key=key,
                company_id=1,
                nit=nit,
                branch_id=branch,
                legal_name=name,
                branch_name=site,
                channel=channel,
                salesperson_code=code,
                is_active=True,
                synced_at=NOW,
            )
            for key, nit, branch, name, site, channel, code in customers
        )
        session.add_all(
            ProductModel(
                id=uuid4(),
                producto_key=sku,
                sku=sku,
                description=name,
                is_active=True,
                commercial_supplier_code=supplier,
                product_group=group,
                synced_at=NOW,
            )
            for sku, name, supplier, group in products
        )
        session.add_all(
            CommercialSupplierModel(id=uuid4(), code=code, name=name)
            for code, name in (("trk-s1", "Alpina"), ("trk-s2", "Darnel"))
        )
    repository = SqlAlchemyBudgetRepository(database)
    for month, lines in SALES.items():
        await repository.replace_month(month, rules.customer_months(lines), NOW, (), lines)
    try:
        yield database
    finally:
        async with database.session_factory() as session, session.begin():
            await _clean(session)
        await database.dispose()


@pytest.fixture
def source(database) -> SqlTrackingSource:
    return SqlTrackingSource(database)


def _query(reps=EVERYONE, assignment=TODAY, **filters) -> LineQuery:
    return LineQuery(
        PERIOD, assignment, reps, {key: tuple(value) for key, value in filters.items()}
    )


async def _level(source, field: str, query: LineQuery, **options) -> dict[str, Measures]:
    return {row.value: row.measures for row in await source.level(query, field, **options)}


async def test_the_reps_add_up_to_the_budgets_board(source, database) -> None:
    board = {
        (item.period, item.code): item
        for item in await SqlAlchemyBudgetRepository(database).rep_months(MONTHS)
    }

    found = await _level(source, "vendedor", _query())
    total = await source.total(_query())

    assert set(found) == {"trk-1", "trk-2", NO_REP}
    for code, row in found.items():
        assert row.net == board[(PERIOD, code)].net
        assert row.customers == board[(PERIOD, code)].customers
        assert row.margin == rules.margin(row.net, board[(PERIOD, code)].cost)
    assert found["trk-1"].last_year_net == board[(LAST_YEAR, "trk-1")].net == D(130)
    # 60 and 30: the month without sales does not count.
    assert found["trk-1"].average_net == D(45) and found["trk-1"].average_months == 2
    assert total.net == sum(row.net for row in found.values()) == D(275)
    assert total.last_year_net == D(130) and total.references == 4 and total.customers == 4


async def test_references_of_a_supplier_sold_to_a_customer(source) -> None:
    customers = await source.level(_query(), "cliente")
    suppliers = await _level(source, "proveedor", _query(cliente=["900"]))

    first = customers[0]
    assert (first.value, first.label) == ("900", "Hotel Uno")
    # Two references of Alpina in two C.O. and two branches; the returned one of Darnel no.
    assert first.measures.references == 2 and first.measures.customers == 2
    assert first.measures.suppliers == 1
    assert suppliers["trk-s1"].references == 2 and suppliers["trk-s1"].net == D(200)
    assert suppliers["trk-s2"].references == 0 and suppliers["trk-s2"].net == D(-5)
    assert suppliers["trk-s1"].variation == D("0.538462")


async def test_what_the_masters_do_not_have_is_kept_without_data(source) -> None:
    groups = {row.value: row for row in await source.level(_query(), "grupo")}
    products = {row.value: row.label for row in await source.level(_query(), "producto")}
    branches = {row.value: row.label for row in await source.level(_query(), "sucursal")}

    assert groups[""].label == "(sin dato)"
    # Darnel's product has no group, «trk-zz» is not in the master and one sale has no SKU.
    assert groups[""].measures.net == D(-5 + 70 + 9 + 1)
    assert sum(row.measures.net for row in groups.values()) == D(275)
    assert products["trk-zz"] == "trk-zz" and products[""] == "(sin dato)"
    assert branches["trk-c1"] == "Sede Norte · 900-001" and branches["trk-gone"] == "(sin dato)"
    assert (await source.total(_query(grupo=[""]))).net == D(75)


async def test_a_customer_lost_since_last_year_is_listed(source) -> None:
    found = await _level(source, "sucursal", _query(proveedor=["trk-s1"], producto=["trk-b"]))

    assert found["trk-c2"].net == 0 and found["trk-c2"].variation == D(-1)


async def test_only_the_given_reps_are_read(source) -> None:
    mine = _query(reps=(LUIS,))

    assert (await source.total(mine)).net == D(71)
    assert set(await _level(source, "cliente", mine)) == {"901"}
    # Asking for another rep's customer, or filtering by it, answers nothing.
    assert await source.level(_query(reps=(LUIS,), cliente=["900"]), "producto") == []
    assert (await source.total(_query(reps=(LUIS,), cliente=["900"]))) == Measures()
    assert [item.value for item in await source.values(mine, "cliente", None, 50)] == ["901"]
    nobody = _query(reps=())
    assert await source.level(nobody, "cliente") == []
    assert await source.total(nobody) == Measures()
    assert await source.values(nobody, "cliente", None, 50) == []


@pytest.mark.parametrize("field", sorted(FIELDS))
async def test_every_field_is_a_level_a_filter_and_a_list(source, field) -> None:
    rows = await source.level(_query(), field)
    values = await source.values(_query(), field, None, 50)

    assert sum(row.measures.net for row in rows) == D(275)
    assert {row.value for row in rows} == {item.value for item in values}
    # The first page brings the total of every row, also of the ones out of it.
    first, whole = await source.first_page(_query(), field, limit=1)
    assert first == rows[:1] and whole == await source.total(_query())
    for row in rows:
        only = replace(_query(), filters={field: (row.value,)})
        assert (await source.total(only)).net == row.measures.net


async def test_the_order_the_pages_and_the_search(source) -> None:
    for sort in SORTS:
        for descending in (True, False):
            rows = await source.level(_query(), "producto", sort=sort, descending=descending)
            assert len(rows) == 5
    down = [row.value for row in await source.level(_query(), "producto")]
    up = [row.value for row in await source.level(_query(), "producto", descending=False)]
    assert down == ["trk-a", "trk-c", "trk-b", "trk-zz", ""] and up == down[::-1]
    # Without a sale last year there is no variation: last, whatever the direction.
    by_variation = [row.value for row in await source.level(_query(), "producto", sort="variation")]
    assert set(by_variation[:2]) == {"trk-a", "trk-b"}
    page = await source.level(_query(), "producto", limit=2, offset=2)
    assert [row.value for row in page] == down[2:4]

    async def search(term: str) -> list[str]:
        return [item.value for item in await source.values(_query(), "cliente", term, 50)]

    assert await search("hotel") == ["900"] and await search("901") == ["901"]
    # A % is a character, not a wildcard.
    assert await search("100%") == ["901"] and await search("%") == ["901"]


async def test_a_closed_month_reads_the_assignment_it_was_closed_with(source, database) -> None:
    async with database.session_factory() as session, session.begin():
        # At the close c1 was Luis's; the picture only has the month's customers.
        for table in ("sales_tracking_assignments", "sales_budget_snapshot_customers"):
            extra = ", net, cost, lines" if "snapshot" in table else ""
            zeros = ", 0, 0, 0" if extra else ""
            await session.execute(
                text(
                    f"insert into {table} (period, customer_key, salesperson_code{extra}) "
                    f"values (:p, 'trk-c1', 'trk-2'{zeros})"
                ),
                {"p": PERIOD},
            )

    assert await source.is_frozen(PERIOD) and not await source.is_frozen(LAST_YEAR)
    frozen = await _level(source, "vendedor", _query(assignment=FROZEN))
    picture = await _level(source, "vendedor", _query(assignment=PICTURE))

    assert frozen["trk-2"].net == D(180) and "trk-1" not in frozen
    assert frozen[NO_REP].net == D(95)
    # A month closed before: c1 from the picture, the rest with today's rep.
    assert picture["trk-2"].net == D(180 + 71) and picture["trk-1"].net == D(15)
