"""Delegación de clientes: classifications, classified people and delegated salespeople."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.customer_delegations.domain.entities import (
    CLASSIFICATION_CREATED,
    SELLER_DELEGATED,
    SELLER_DELEGATION_ENDED,
    USER_CLASSIFICATION_ENDED,
    USER_CLASSIFIED,
)
from tests.modules.customer_delegations.conftest import TODAY

DAY = timedelta(days=1)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def manager(world):
    return world.leader("bi", "director.bi@jdh.com.co")


def classify(world, manager, email, classification, **dates):
    return run(
        world.service.classify(
            manager,
            email,
            classification.id,
            dates.get("valid_from", TODAY),
            dates.get("valid_until"),
            dates.get("note"),
        )
    )


# ------------------------------------------------------------------ who manages


def test_the_leaders_admins_and_directors_manage_coordinators_and_advisors_do_not(world) -> None:
    bi_leader = world.leader("bi", "lider.bi@jdh.com.co")
    comercial_leader = world.leader("comercial", "lider.comercial@jdh.com.co")
    director = world.member(
        "comercial", "director@jdh.com.co", [("comercial-director", "manage")], "Director"
    )
    coordinator = world.member(
        "comercial", "coordinador@jdh.com.co", [("cotizador", "manage")], "Coordinador"
    )
    advisor = world.advisor("asesor@jdh.com.co")

    for person in (world.admin, bi_leader, comercial_leader, director):
        assert run(world.service.permissions(person)) == (True, True)
    for person in (coordinator, advisor):
        assert run(world.service.permissions(person)) == (False, False)


def test_read_sees_and_changes_nothing(world, manager) -> None:
    reader = world.member("bi", "lector@jdh.com.co", [("delegacion-clientes", "read")])
    world.advisor("supernumeraria@jdh.com.co")

    assert run(world.service.permissions(reader)) == (True, False)
    assert len(run(world.service.classifications(reader))) == 3
    with pytest.raises(ForbiddenError):
        classify(world, reader, "supernumeraria@jdh.com.co", world.supernumerario)
    with pytest.raises(ForbiddenError):
        run(world.service.create_classification(reader, "Otra", None, "assigned"))


# ------------------------------------------------------------------ classifications


def test_a_classification_gets_a_key_and_a_unique_name(world, manager) -> None:
    made = run(world.service.create_classification(manager, "Práctica comercial", None, "assigned"))

    assert made.key == "practica-comercial" and made.access_level == "assigned"
    with pytest.raises(ConflictError):
        run(world.service.create_classification(manager, "práctica comercial", None, "all"))
    assert world.area_repository.events[-1].action == CLASSIFICATION_CREATED


def test_the_level_never_changes_and_the_rest_does(world, manager) -> None:
    with pytest.raises(ConflictError):
        run(world.service.update_classification(manager, world.reemplazo.id, access_level="all"))

    renamed = run(
        world.service.update_classification(
            manager, world.reemplazo.id, name="Reemplazo temporal", is_active=False
        )
    )
    assert renamed.name == "Reemplazo temporal" and not renamed.is_active
    assert renamed.access_level == "assigned"


# ------------------------------------------------------------------ classified people


def test_post_classifies_by_email_and_warns_without_the_quoter(world, manager) -> None:
    world.member("bi", "practicante@jdh.com.co", [("documentos", "read")])
    world.advisor("supernumeraria@jdh.com.co")

    without = classify(world, manager, "practicante@jdh.com.co", world.supernumerario)
    quotes = classify(world, manager, "supernumeraria@jdh.com.co", world.reemplazo)

    assert not without.has_quoter_access and without.warnings == ("sin_cotizador",)
    assert quotes.has_quoter_access and quotes.warnings == ()
    assert quotes.status == "vigente" and quotes.classification.name == "Reemplazo"
    assert world.area_repository.events[-1].action == USER_CLASSIFIED


def test_post_refuses_an_unknown_email_a_second_classification_and_an_inactive_person(
    world, manager
) -> None:
    world.advisor("supernumeraria@jdh.com.co")
    world.directory.sign_in("retirada@jdh.com.co", is_active=False)

    with pytest.raises(NotFoundError):
        classify(world, manager, "nadie@jdh.com.co", world.supernumerario)
    with pytest.raises(InvalidInputError):
        classify(
            world,
            manager,
            "supernumeraria@jdh.com.co",
            world.supernumerario,
            valid_until=TODAY - DAY,
        )
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    with pytest.raises(ConflictError):
        classify(world, manager, "supernumeraria@jdh.com.co", world.reemplazo)
    with pytest.raises(ConflictError):
        classify(world, manager, "retirada@jdh.com.co", world.supernumerario)


def test_put_changes_only_a_classification_in_force(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")

    with pytest.raises(NotFoundError):
        run(
            world.service.reclassify(manager, person.user_id, world.reemplazo.id, TODAY, None, None)
        )

    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    changed = run(
        world.service.reclassify(
            manager, person.user_id, world.reemplazo.id, TODAY, TODAY + 10 * DAY, "vacaciones"
        )
    )
    assert changed.classification.id == world.reemplazo.id
    assert changed.classified.valid_until == TODAY + 10 * DAY
    assert world.area_repository.events[-1].detail["before"]["classification_name"] == (
        "Supernumerario"
    )


def test_all_is_refused_to_who_already_sees_everything_or_leads_a_team(world, manager) -> None:
    world.member("bi", "analista@jdh.com.co", [("cotizador", "manage")])
    world.advisor("coordinador@jdh.com.co")
    world.roster.coordinators["S01"] = "coordinador@jdh.com.co"
    world.advisor("asesora@jdh.com.co")

    with pytest.raises(InvalidInputError, match="ya ve todos los clientes"):
        classify(world, manager, "analista@jdh.com.co", world.call_center)
    with pytest.raises(InvalidInputError, match="coordinador con equipo"):
        classify(world, manager, "coordinador@jdh.com.co", world.call_center)
    # «assigned» is fine for a coordinator; «all» for anyone else.
    classify(world, manager, "coordinador@jdh.com.co", world.reemplazo)
    assert classify(world, manager, "asesora@jdh.com.co", world.call_center).status == "vigente"


def test_removing_the_classification_ends_every_delegation(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    run(world.service.delegate(manager, person.user_id, ["0052", "0099"], TODAY, TODAY, None))

    run(world.service.unclassify(manager, person.user_id))

    assert all(row.ended_at for row in world.repository.rows.values())
    actions = [event.action for event in world.area_repository.events[-3:]]
    assert actions == [USER_CLASSIFICATION_ENDED, SELLER_DELEGATION_ENDED, SELLER_DELEGATION_ENDED]
    page = run(world.service.classified_users(manager))
    assert page.total == 0
    history = run(world.service.classified_users(manager, status="vencido"))
    assert history.total == 1
    with pytest.raises(NotFoundError):
        run(world.service.unclassify(manager, person.user_id))


# ------------------------------------------------------------------ delegations


def test_delegations_need_a_classification_in_force_of_any_level(world, manager) -> None:
    person = world.advisor("asesora@jdh.com.co")

    with pytest.raises(InvalidInputError, match="clasificación vigente"):
        run(world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY, None))

    classify(world, manager, "asesora@jdh.com.co", world.call_center)
    made = run(
        world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY + DAY, "lista")
    )
    assert [(view.delegation.seller_code, view.status) for view in made] == [("0052", "vigente")]
    assert made[0].seller_name == "GOMEZ JUAN"
    assert world.area_repository.events[-1].action == SELLER_DELEGATED


def test_delegations_refuse_bad_codes_dates_own_code_and_overlaps(world, manager) -> None:
    ana = world.advisor("ana.vendedora@jdh.com.co")  # seller 0051 by e-mail
    classify(world, manager, "ana.vendedora@jdh.com.co", world.reemplazo)

    with pytest.raises(NotFoundError):
        run(world.service.delegate(manager, ana.user_id, ["9999"], TODAY, TODAY, None))
    with pytest.raises(NotFoundError):  # 0010 is inactive
        run(world.service.delegate(manager, ana.user_id, ["0010"], TODAY, TODAY, None))
    with pytest.raises(InvalidInputError):
        run(world.service.delegate(manager, ana.user_id, ["0052"], TODAY, TODAY - DAY, None))
    with pytest.raises(ConflictError, match="propio código"):
        run(world.service.delegate(manager, ana.user_id, ["0051"], TODAY, TODAY, None))

    run(world.service.delegate(manager, ana.user_id, ["0052"], TODAY, TODAY + 5 * DAY, None))
    with pytest.raises(ConflictError, match="se cruzan"):
        run(
            world.service.delegate(
                manager, ana.user_id, ["0052"], TODAY + 5 * DAY, TODAY + 9 * DAY, None
            )
        )
    # The day after is fine.
    run(
        world.service.delegate(
            manager, ana.user_id, ["0052"], TODAY + 6 * DAY, TODAY + 9 * DAY, None
        )
    )


def test_a_delegation_is_extended_ended_and_has_a_status(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    [now] = run(world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY, None))
    [later] = run(
        world.service.delegate(
            manager, person.user_id, ["0099"], TODAY + 3 * DAY, TODAY + 4 * DAY, None
        )
    )

    assert later.status == "programada"
    extended = run(
        world.service.change_delegation(manager, now.delegation.id, valid_until=TODAY + 2 * DAY)
    )
    assert extended.delegation.valid_until == TODAY + 2 * DAY and extended.status == "vigente"
    with pytest.raises(InvalidInputError):
        run(world.service.change_delegation(manager, now.delegation.id, valid_until=TODAY - DAY))

    run(world.service.end_delegation(manager, now.delegation.id))
    with pytest.raises(ConflictError):
        run(world.service.end_delegation(manager, now.delegation.id))
    views = run(world.service.user_delegations(manager, person.user_id, include_ended=True))
    assert {view.delegation.seller_code: view.status for view in views} == {
        "0052": "terminada",
        "0099": "programada",
    }
    world.calendar.day = TODAY + 5 * DAY
    views = run(world.service.user_delegations(manager, person.user_id, include_ended=True))
    assert {view.delegation.seller_code: view.status for view in views}["0099"] == "vencida"


def test_the_people_list_searches_by_person_or_salesperson(world, manager) -> None:
    one = world.advisor("supernumeraria@jdh.com.co")
    world.advisor("reemplazo@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    classify(world, manager, "reemplazo@jdh.com.co", world.reemplazo)
    run(world.service.delegate(manager, one.user_id, ["0052"], TODAY, TODAY, None))

    assert run(world.service.classified_users(manager)).total == 2
    by_seller = run(world.service.classified_users(manager, q="gomez"))
    assert [item.user.email for item in by_seller.items] == ["supernumeraria@jdh.com.co"]
    assert [s.delegation.seller_code for s in by_seller.items[0].active_sellers] == ["0052"]
    by_class = run(world.service.classified_users(manager, classification_id=world.reemplazo.id))
    assert [item.user.email for item in by_class.items] == ["reemplazo@jdh.com.co"]
    counts = {item.name: item.user_count for item in run(world.service.classifications(manager))}
    assert counts["Supernumerario"] == 1 and counts["Reemplazo"] == 1


def test_the_sellers_search_says_who_has_each_one(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    run(world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY + DAY, None))

    page = run(world.service.sellers(manager, q="0052"))

    [item] = page.items
    assert item.name == "GOMEZ JUAN" and item.coordinator_name == "SUPERVISOR UNO"
    assert item.delegates == (("supernumeraria@jdh.com.co", TODAY + DAY),)
    # Inactive salespeople are not offered.
    assert run(world.service.sellers(manager, q="0010")).total == 0


def test_me_and_the_log(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    run(world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY + DAY, None))

    mine = run(world.service.my_delegation(person))
    assert mine.classification.key == "supernumerario"
    assert [(s.code, s.valid_until) for s in mine.sellers] == [("0052", TODAY + DAY)]
    assert run(world.service.my_delegation(manager)).classification is None

    log = run(world.service.history(manager, person.user_id))
    assert [item.action for item in log.items] == [SELLER_DELEGATED, USER_CLASSIFIED]
    assert log.items[0].user_name == "supernumeraria@jdh.com.co"
    # The keys the UI builds each line from.
    delegated, classified = log.items[0].detail, log.items[1].detail
    assert delegated["seller_code"] == "0052" and delegated["seller_name"] == "GOMEZ JUAN"
    assert delegated["valid_from"] == "2026-12-21" and delegated["valid_until"] == "2026-12-22"
    assert delegated["reason"] is None
    assert delegated["before"] is None and delegated["after"]["seller_code"] == "0052"
    assert classified["classification_name"] == "Supernumerario"
    assert classified["note"] is None and classified["valid_until"] is None


def test_a_change_logs_before_and_after(world, manager) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)
    [made] = run(world.service.delegate(manager, person.user_id, ["0052"], TODAY, TODAY, "vac"))

    run(world.service.change_delegation(manager, made.delegation.id, valid_until=TODAY + DAY))

    detail = world.area_repository.events[-1].detail
    assert detail["before"]["valid_until"] == "2026-12-21"
    assert detail["after"]["valid_until"] == "2026-12-22"
    assert detail["valid_until"] == "2026-12-22" and detail["reason"] == "vac"


def test_the_changed_classification_comes_with_its_people(world, manager) -> None:
    world.advisor("supernumeraria@jdh.com.co")
    classify(world, manager, "supernumeraria@jdh.com.co", world.supernumerario)

    renamed = run(
        world.service.update_classification(manager, world.supernumerario.id, name="Supernum")
    )

    assert renamed.user_count == 1
