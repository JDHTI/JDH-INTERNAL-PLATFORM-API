"""The sales scope with the delegations, and where it reaches (2026-12-21).

The leaks that must never happen: the commercial budget never takes the delegations, and a
delegated salesperson never gives a coordinator's powers.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.core.config import Environment, Settings
from app.core.errors import ForbiddenError
from app.main import create_app
from app.modules.commercial_budget.application.service import BudgetService
from app.modules.customer_delegations.application.scope import DelegatedSalesScope
from app.modules.identity.domain.principal import SELLER_VIEW, ViewSubject
from app.modules.salespeople.application.service import SalesScopeService
from tests.modules.commercial_budget.fakes import FakeRepository, FakeWarehouse, Policy, rep, sold
from tests.modules.customer_delegations.conftest import TODAY

DAY = timedelta(days=1)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def manager(world):
    return world.leader("comercial", "lider.comercial@jdh.com.co")


def scope(world, *, all_level: bool = True) -> DelegatedSalesScope:
    return DelegatedSalesScope(
        world.scopes, world.repository, world.calendar, world.roster, all_level=all_level
    )


def classify(world, manager, email, classification, until=None):
    return run(world.service.classify(manager, email, classification.id, TODAY, until, None))


def delegate(world, manager, person, codes, until=TODAY):
    return run(world.service.delegate(manager, person.user_id, codes, TODAY, until, None))


# ------------------------------------------------------------------ the wrapper


def test_a_delegation_turns_none_into_mine_until_the_day_after_it_ends(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    assert run(scope(world).scope_for(person)).scope == "none"

    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    delegate(world, manager, person, ["0052"], until=TODAY + DAY)
    found = run(scope(world).scope_for(person))

    assert (found.scope, found.codes, found.delegated_codes) == ("mine", ("0052",), ("0052",))
    assert found.delegated == (("0052", TODAY + DAY),)
    assert found.base_codes == ()

    world.calendar.day = TODAY + DAY
    assert run(scope(world).scope_for(person)).allows("0052")
    world.calendar.day = TODAY + 2 * DAY
    gone = run(scope(world).scope_for(person))
    assert gone.scope == "none" and not gone.allows("0052")
    assert gone.ended_delegations == (("0052", TODAY + DAY),)


def test_ending_the_delegation_or_the_classification_takes_the_access_at_once(
    world, manager
) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    [made] = delegate(world, manager, person, ["0052"], until=TODAY + 5 * DAY)

    run(world.service.end_delegation(manager, made.delegation.id))
    ended = run(scope(world).scope_for(person))
    assert ended.scope == "none" and ended.ended_delegations == (("0052", TODAY),)

    delegate(world, manager, person, ["0099"], until=TODAY + 5 * DAY)
    run(world.service.unclassify(manager, person.user_id))
    assert not run(scope(world).scope_for(person)).allows("0099")


def test_a_deactivated_classification_gives_nothing(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    delegate(world, manager, person, ["0052"])

    run(world.service.update_classification(manager, world.supernumerario.id, is_active=False))

    assert not run(scope(world).scope_for(person)).allows("0052")


def test_all_counts_only_in_the_quoter_never_in_list_updates_nor_supports(world, manager) -> None:
    person = world.advisor("asesora@jdh.com.co")
    classify(world, manager, "asesora@jdh.com.co", world.call_center)
    delegate(world, manager, person, ["0052"])

    quoter = run(scope(world).scope_for(person))
    supports = run(scope(world, all_level=False).scope_for(person))

    assert quoter.scope == "all" and quoter.is_all
    assert quoter.list_scope is not None
    assert (quoter.list_scope.scope, quoter.list_scope.codes) == ("mine", ("0052",))
    assert (supports.scope, supports.codes) == ("mine", ("0052",))


def test_whoever_already_sees_everything_or_acts_in_a_view_gets_nothing_added(
    world, manager
) -> None:
    analyst = world.member("bi", "analista@jdh.com.co", [("cotizador", "manage")])
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    delegate(world, manager, person, ["0052"])

    assert run(scope(world).scope_for(analyst)).delegated_codes == ()
    viewing = person.viewing(
        ViewSubject(SELLER_VIEW, "0099", "OTRO", None, None, "Asesor comercial")
    )
    viewed = run(scope(world).scope_for(viewing))
    assert viewed.codes == ("0099",) and viewed.delegated_codes == ()


def test_a_coordinators_delegated_seller_never_joins_their_team(world, manager) -> None:
    coordinator = world.advisor("coordinador@jdh.com.co")
    world.roster.coordinators["S01"] = "coordinador@jdh.com.co"  # team 0051 and 0052
    classify(world, manager, "coordinador@jdh.com.co", world.reemplazo)
    delegate(world, manager, coordinator, ["0099"])  # of team S02

    found = run(scope(world).scope_for(coordinator))

    assert found.scope == "team"
    assert set(found.codes) == {"0051", "0052", "0099"}
    assert found.delegated_codes == ("0099",)
    assert set(found.base_codes) == {"0051", "0052"}


# ------------------------------------------------------------------ the budget


def test_the_container_gives_the_delegations_only_to_the_quoter_and_the_supports() -> None:
    v1 = create_app(Settings(ENVIRONMENT=Environment.TEST)).state.container.v1_container

    budget = v1.commercial_budget_service()
    quoter = v1.quotation_service()
    supports = v1.supplier_support_service()

    assert type(budget.scopes) is SalesScopeService
    assert isinstance(quoter.sales, DelegatedSalesScope) and quoter.sales.all_level
    assert isinstance(supports.sales, DelegatedSalesScope) and not supports.sales.all_level


def test_a_delegate_neither_sees_nor_fills_the_holders_budget(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    delegate(world, manager, person, ["0052"])
    repository = FakeRepository()
    repository.assign("c1", "0052", "Gomez")
    budget = BudgetService(
        repository,
        FakeWarehouse({"2026-09": [sold("c1", "1000", "800")]}, [rep("0052", "Gomez Juan")]),
        # The delegate fills budgets: it is their scope that keeps them out.
        Policy(managers={person.email}),
        Policy(),
        world.scopes,
        start_period="2026-01",
        backfill_months=3,
        today=lambda: TODAY,
    )
    run(budget.refresh())

    # The quoter's scope opens the salesperson; the budget's never does.
    assert run(scope(world).scope_for(person)).allows("0052")
    assert run(budget.permissions(person)).scope == "none"
    assert run(budget.board(person, "2026-09")).rows == []
    with pytest.raises(ForbiddenError, match="alcance"):
        run(
            budget.update_budgets(
                person, "2026-09", [{"salesperson_code": "0052", "budget_sales": 1}]
            )
        )
