"""Opt-in: the budget repository on PostgreSQL, migrated to head (0093).

Runs with ``COMMERCIAL_BUDGET_TEST_DATABASE_URL`` (never the shared database: it replaces
``sales_reps``).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.commercial_budget.domain import rules
from app.modules.commercial_budget.domain.entities import (
    CLOSED,
    COLLECTION_RULE,
    FILE,
    MANUAL,
    NO_REP,
    OPEN,
    SaleLine,
)
from app.modules.commercial_budget.domain.entities import Snapshot as Picture
from app.modules.commercial_budget.infrastructure.models import (
    CollectionMonthCustomerModel,
    SalesBudgetChangeModel,
    SalesBudgetModel,
    SalesBudgetPeriodModel,
    SalesBudgetSnapshotCustomerModel,
    SalesBudgetSnapshotRepModel,
    SalesMonthCustomerModel,
    SalesMonthLineModel,
    SalesMonthLoadModel,
    SalesTrackingAssignmentModel,
)
from app.modules.commercial_budget.infrastructure.repository import SqlAlchemyBudgetRepository
from app.modules.commercial_masters.infrastructure.models import CustomerModel
from tests.modules.commercial_budget.fakes import paid, rep, sold

pytestmark = pytest.mark.skipif(
    not os.getenv("COMMERCIAL_BUDGET_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

# Months no real budget uses.
PERIOD, BEFORE, LAST_YEAR = "2001-03", "2001-02", "2000-03"
NOW = datetime(2001, 4, 2, tzinfo=UTC)
D = Decimal
# Customer branches only this test uses (deleted before and after).
C1, C2, NOBODY = "bit-c1", "bit-c2", "bit-nobody"


@pytest.fixture
async def repository():
    database = Database(os.environ["COMMERCIAL_BUDGET_TEST_DATABASE_URL"])
    customers = [
        (C1, "101", "Ana"),
        (C2, "102", "Luis"),
        (NOBODY, None, None),
    ]
    async with database.session_factory() as session, session.begin():
        await session.execute(delete(CustomerModel).where(CustomerModel.cliente_key.like("bit-%")))
        session.add_all(
            CustomerModel(
                id=uuid4(),
                cliente_key=key,
                company_id=1,
                nit=key,
                salesperson_code=code,
                salesperson_name=name,
                is_active=True,
                synced_at=NOW,
            )
            for key, code, name in customers
        )
    try:
        yield SqlAlchemyBudgetRepository(database)
    finally:
        async with database.session_factory() as session, session.begin():
            await session.execute(
                delete(CustomerModel).where(CustomerModel.cliente_key.like("bit-%"))
            )
            for model in (
                CollectionMonthCustomerModel,
                SalesMonthCustomerModel,
                SalesMonthLineModel,
                SalesMonthLoadModel,
                SalesTrackingAssignmentModel,
                SalesBudgetModel,
                SalesBudgetChangeModel,
                SalesBudgetPeriodModel,
                SalesBudgetSnapshotRepModel,
                SalesBudgetSnapshotCustomerModel,
            ):
                await session.execute(
                    delete(model).where(model.period.in_([PERIOD, BEFORE, LAST_YEAR]))
                )
        await database.dispose()


async def test_the_collection_is_grouped_with_the_sales_by_current_rep(repository) -> None:
    load = await repository.replace_month(
        PERIOD,
        [sold(C1, "10", "8")],
        NOW,
        # C2 pays with no sale in the month; NOBODY has no rep.
        [paid(C1, "6"), paid(C2, "9", 2), paid(NOBODY, "1")],
    )
    assert load.collection == D(16)
    assert (await repository.loads())[PERIOD].collection == D(16)

    months = {(item.period, item.code): item for item in await repository.rep_months([PERIOD])}

    assert months[(PERIOD, "101")].collection == D(6)
    assert months[(PERIOD, "102")].net == 0 and months[(PERIOD, "102")].collection == D(9)
    assert months[(PERIOD, "102")].customers == 0
    assert months[(PERIOD, NO_REP)].collection == D(1)

    # The collection alone, with the rule by account: the sales stay.
    await repository.replace_collection(PERIOD, [paid(C1, "4")])
    again = (await repository.loads())[PERIOD]
    assert again.collection == D(4) and again.net == load.net
    assert again.collection_rule == COLLECTION_RULE


def _line(customer: str, sku: str, net: str, co: str = "001") -> SaleLine:
    return SaleLine(customer, sku, co, D(net), D(net) / 2, D(1), 1)


async def _nets(repository, period: str) -> dict[tuple[str, str], Decimal]:
    async with repository.database.session_factory() as session:
        models = (
            await session.execute(
                select(SalesMonthLineModel).where(SalesMonthLineModel.period == period)
            )
        ).scalars()
        return {(item.customer_key, item.sku): item.net for item in models}


async def test_the_lines_of_a_month_are_replaced_and_a_closed_one_changes_nothing(
    repository,
) -> None:
    async def copy(*lines: SaleLine):
        return await repository.replace_month(
            PERIOD, rules.customer_months(lines), NOW, [paid(C1, "1")], lines
        )

    await copy(_line(C1, "a", "10"), _line(C1, "b", "5"))
    await copy(_line(C1, "a", "12"), _line(C2, "", "3"))
    kept = {(C1, "a"): D(12), (C2, ""): D(3)}
    assert await _nets(repository, PERIOD) == kept
    load = (await repository.loads())[PERIOD]
    assert load.detail_lines == 2 and load.net == D(15)

    # A copy that arrives after the close: neither the lines nor the totals move.
    await repository.close(PERIOD, Picture([]), 0, "lider", NOW)
    assert (await copy(_line(C1, "a", "99"))).net == D(15)
    assert await _nets(repository, PERIOD) == kept
    assert (await repository.loads())[PERIOD] == load
    months = await repository.rep_months([PERIOD])
    assert sum(item.net for item in months) == D(15)


async def test_a_month_closed_without_lines_gets_them_with_its_totals(repository) -> None:
    await repository.replace_month(PERIOD, [sold(C1, "7", "6")], NOW)
    assert (await repository.loads())[PERIOD].detail_lines is None
    await repository.close(PERIOD, Picture([]), 0, "lider", NOW)

    lines = [_line(C1, "a", "8")]
    await repository.replace_month(PERIOD, rules.customer_months(lines), NOW, (), lines)

    assert await _nets(repository, PERIOD) == {(C1, "a"): D(8)}
    assert sum(item.net for item in await repository.rep_months([PERIOD])) == D(8)


async def test_a_close_over_another_copy_is_refused(repository) -> None:
    lines = [_line(C1, "a", "8")]
    await repository.replace_month(BEFORE, rules.customer_months(lines), NOW, (), lines)
    await repository.replace_month(PERIOD, rules.customer_months(lines), NOW, (), lines)
    seen = {month: load.loaded_at for month, load in (await repository.loads()).items()}
    copied = {month: seen[month] for month in (PERIOD, BEFORE)}
    later = datetime(2001, 4, 3, tzinfo=UTC)
    await repository.replace_month(BEFORE, rules.customer_months(lines), later, (), lines)

    with pytest.raises(ConflictError, match="ventas"):
        await repository.close(PERIOD, Picture([]), 0, "lider", NOW, copied)
    assert (await repository.period(PERIOD)).status == OPEN
    copied[BEFORE] = later
    closed = await repository.close(PERIOD, Picture([]), 0, "lider", NOW, copied)
    assert closed.status == CLOSED


async def _frozen(repository) -> dict[str, str | None]:
    A = SalesTrackingAssignmentModel
    async with repository.database.session_factory() as session:
        models = (await session.execute(select(A).where(A.period == PERIOD))).scalars()
        return {item.customer_key: item.salesperson_code for item in models}


async def test_the_close_freezes_who_had_each_customer_of_its_five_months(repository) -> None:
    async def copy(period: str, *lines: SaleLine) -> None:
        await repository.replace_month(period, rules.customer_months(lines), NOW, (), lines)

    # C2 bought only the month before, NOBODY only last year; «bit-gone» left the master.
    await copy(PERIOD, _line(C1, "a", "10"), _line("bit-gone", "a", "1"))
    await copy(BEFORE, _line(C2, "a", "5"))
    await copy(LAST_YEAR, _line(NOBODY, "a", "4"))

    await repository.close(PERIOD, Picture([]), 0, "lider", NOW)
    async with repository.database.session_factory() as session, session.begin():
        await session.execute(
            update(CustomerModel).where(CustomerModel.cliente_key == C2).values(
                salesperson_code="999"
            )
        )  # fmt: skip

    assert await _frozen(repository) == {C1: "101", C2: "102", NOBODY: None, "bit-gone": None}
    await repository.reopen(PERIOD, "lider", NOW)
    assert await _frozen(repository) == {}


async def test_months_budgets_close_and_reopen(repository) -> None:
    await repository.replace_month(PERIOD, [sold(C1, "10", "8"), sold(C2, "5", "4")], NOW)
    load = await repository.replace_month(
        PERIOD, [sold(C1, "12", "9", 3), sold(C2, "-2", "-1"), sold(NOBODY, "4", "3")], NOW
    )
    await repository.replace_month(BEFORE, [sold(C1, "7", "6")], NOW)
    assert (load.customers, load.lines, load.net) == (3, 5, D(14))
    assert {PERIOD, BEFORE} <= set(await repository.loads())
    # Grouped in the database by each customer's current rep; no rep goes to «sin vendedor».
    months = {(item.period, item.code): item for item in await repository.rep_months([PERIOD])}
    assert months[(PERIOD, "101")].net == D(12) and months[(PERIOD, "101")].customers == 1
    assert months[(PERIOD, "102")].net == D(-2) and months[(PERIOD, "102")].customers == 0
    assert months[(PERIOD, NO_REP)].net == D(4) and months[(PERIOD, "101")].name == "Ana"

    assert await repository.replace_reps([rep("101", "Ana"), rep("102", "Luis")], NOW) == 2
    assert set(await repository.reps()) == {"101", "102"}

    first = await repository.save_budgets(
        PERIOD,
        {"101": {"budget_sales": D(1000)}},
        {},
        actor="bi",
        source=MANUAL,
        note=None,
        now=NOW,
    )
    second = await repository.save_budgets(
        PERIOD,
        {"101": {"budget_margin": D("0.18")}, "102": {"budget_customers": 12}},
        {"101": 1},
        actor="bi",
        source=FILE,
        note="Ppto.xlsx",
        now=datetime(2001, 4, 2, 1, tzinfo=UTC),
    )
    assert first[0].version == 1 and {b.version for b in second} == {2, 1}
    budgets = await repository.budgets(PERIOD)
    assert budgets["101"].budget_sales == D(1000) and budgets["101"].budget_margin == D("0.18")
    with pytest.raises(ConflictError):
        await repository.save_budgets(
            PERIOD, {"101": {"budget_sales": D(1)}}, {"101": 1}, actor="bi", source=MANUAL,
            note=None, now=NOW,
        )  # fmt: skip
    history = await repository.changes(PERIOD, "101", 10)
    assert [item.source for item in history] == [FILE, MANUAL]

    month = await repository.period(PERIOD)
    rows = rules.build_rows(
        PERIOD,
        months=await repository.rep_months([PERIOD, BEFORE]),
        reps=await repository.reps(),
        budgets=budgets,
    )
    picture = Picture(rows)
    with pytest.raises(ConflictError):
        await repository.close(PERIOD, picture, month.version - 1, "lider", NOW)
    closed = await repository.close(PERIOD, picture, month.version, "lider", NOW)
    assert closed.status == CLOSED
    frozen = {row.code: row for row in await repository.snapshot(PERIOD)}
    assert frozen["101"].current.net == D(12) and frozen["101"].average.net == D(7)
    assert frozen["101"].budget.budget_margin == D("0.18")
    assert await repository.snapshot_customers(PERIOD) == 3
    with pytest.raises(ConflictError):
        await repository.save_budgets(
            PERIOD, {"101": {"budget_sales": D(1)}}, {}, actor="bi", source=MANUAL, note=None,
            now=NOW,
        )  # fmt: skip

    reopened = await repository.reopen(PERIOD, "lider", NOW)
    assert reopened.status == OPEN and await repository.snapshot(PERIOD) == []
