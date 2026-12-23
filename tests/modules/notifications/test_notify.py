"""Notices of the platform's modules: routing, audience, links, idempotency, the bells."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.errors import InvalidInputError
from app.modules.areas.domain.catalog import get_module
from app.modules.notifications.domain.catalog import TYPES, Link, NotificationType, path_for
from app.modules.notifications.domain.entities import (
    AudienceType,
    IngestCommand,
    PushSubscription,
    Routing,
    Scope,
    Source,
)
from tests.modules.fakes import principal

ALZA = "costos.alza-aprobada"
PARAMS = {"request_id": "r-1"}


def _notify(world, key="alza:r-1:aprobada", **fields):
    values = {
        "key": key,
        "title": "Alza de precios: Alpina",
        "summary": "3 productos, vigencia desde 2026-12-15",
        "params": PARAMS,
    }
    values.update(fields)
    return world.service.notify(ALZA, **values)


def test_every_link_of_the_catalog_points_to_a_module_of_the_areas() -> None:
    for kind in TYPES:
        assert kind.default_area_slugs
        for link in kind.links:
            assert get_module(link.module) is not None, (kind.key, link.module)
            assert link.path.startswith("/{area}/")


async def test_the_default_areas_receive_it_with_the_page_of_their_module(world) -> None:
    director = principal("director@jdh.com.co")
    buyer = principal("compras@jdh.com.co")
    # Comercial's directors read «Cambios de precio», without costs (2026-12-15).
    comercial = world.areas.area("comercial", (director.user_id, "productos-cambios-precio"))
    world.areas.area("abastecimiento", (buyer.user_id, "acumulado-alzas"))
    world.directory.employee(user_id=director.user_id)

    result = await _notify(world, data={"productos": 3})

    assert result.recipients == 1 and result.duplicate is False
    assert result.area_slugs == ("comercial",)
    # The type's links, in order, are the modules whose readers receive it.
    assert world.areas.calls == [
        ("comercial", ("acumulado-alzas", "productos-alzas", "productos-cambios-precio"))
    ]
    feed = await world.service.feed(director, scope=Scope.WORKSPACE)
    item = feed.items[0]
    assert item.href == "/comercial/maestros/productos?vista=cambios"
    assert item.notification.source is Source.PLATAFORMA
    assert item.notification.type_key == ALZA and item.notification.data == {"productos": 3}
    assert item.notification.audience_type is AudienceType.USUARIOS
    assert item.notification.audience_values == ["comercial"]
    row = world.repository.rows[0]
    assert row.area_id == comercial and row.employee_id is not None
    assert (await world.service.feed(buyer)).total == 0


async def test_ti_routing_chooses_the_areas_or_turns_the_type_off(world) -> None:
    director = principal("director@jdh.com.co")
    buyer = principal("compras@jdh.com.co")
    world.areas.area("comercial", (director.user_id, "productos-alzas"))
    world.areas.area("abastecimiento", (buyer.user_id, "acumulado-alzas"))
    world.repository.routes[ALZA] = Routing(True, ("abastecimiento", "comercial"))

    result = await _notify(world)

    assert result.recipients == 2 and result.area_slugs == ("abastecimiento", "comercial")
    assert (await world.service.feed(buyer)).items[0].href == "/abastecimiento/acumulado-alzas"

    world.repository.routes[ALZA] = Routing(False, ("comercial",))
    off = await _notify(world, key="alza:r-2:aprobada")
    assert (off.id, off.recipients) == (None, 0)


async def test_one_notice_per_person_never_to_who_raised_it(world) -> None:
    jefe = principal("jefe@jdh.com.co")
    ana = principal("ana@jdh.com.co")
    world.areas.area(
        "comercial", (jefe.user_id, "productos-alzas"), (ana.user_id, "productos-alzas")
    )
    world.areas.area("bi", (ana.user_id, "productos-alzas"))
    world.repository.routes[ALZA] = Routing(True, ("comercial", "bi"))

    result = await _notify(world, actor=jefe)

    assert result.recipients == 1 and result.area_slugs == ("comercial",)
    assert (await world.service.feed(jefe)).total == 0
    feed = await world.service.feed(ana)
    assert feed.total == 1 and feed.items[0].href == "/comercial/maestros/productos?vista=alzas"
    notice = feed.items[0].notification
    assert notice.actor_user_id == jefe.user_id and notice.created_by == jefe.email


async def test_a_notice_for_one_person_reaches_nobody_else(world) -> None:
    ana = principal("ana@jdh.com.co")
    luis = principal("luis@jdh.com.co")
    guest = principal("fuera@jdh.com.co")
    jefe = principal("jefe@jdh.com.co")
    world.areas.area(
        "comercial",
        (ana.user_id, "productos-alzas"),
        (luis.user_id, "productos-alzas"),
        (jefe.user_id, "productos-alzas"),
    )

    result = await _notify(world, actor=jefe, only=[ana.user_id, guest.user_id, jefe.user_id])

    assert result.recipients == 2
    assert (await world.service.feed(luis)).total == 0
    assert (await world.service.feed(jefe)).total == 0
    feed = await world.service.feed(ana)
    assert feed.items[0].href == "/comercial/maestros/productos?vista=alzas"
    # Outside the areas of the type they are told all the same, without a page.
    assert (await world.service.feed(guest)).items[0].href == "/"


async def test_the_key_makes_a_repeat_harmless(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))

    first = await _notify(world)
    again = await _notify(world)

    assert again.duplicate is True and again.id == first.id and again.recipients == 0
    assert (await world.service.feed(ana)).total == 1


async def test_nobody_to_tell_stores_nothing(world) -> None:
    world.areas.area("comercial")

    result = await _notify(world)

    assert (result.id, result.recipients) == (None, 0)
    assert world.repository.notifications == {}


async def test_a_missing_area_is_skipped(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.areas.area("bi", (ana.user_id, "productos-alzas"))
    world.repository.routes[ALZA] = Routing(True, ("borrada", "bi"))

    result = await _notify(world)

    assert result.recipients == 1 and result.area_slugs == ("bi",)


async def test_an_unknown_type_or_a_missing_param_is_refused(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))

    with pytest.raises(InvalidInputError, match="no existe"):
        await world.service.notify("otro.tipo", key="k", title="t")
    # Today's links need no param; a template with one must get it.
    kind = TYPES[0]
    detail = NotificationType("x", "x", "x", "x", links=(Link("acumulado-alzas", "/{area}/{id}"),))
    assert path_for(detail, "acumulado-alzas", "bi", {"id": 7}) == "/bi/7"
    with pytest.raises(InvalidInputError, match="Falta id"):
        path_for(detail, "acumulado-alzas", "bi", {})
    assert path_for(kind, None, "bi", {}) == "/bi"


async def test_push_opens_the_page_of_each_person(world) -> None:
    ana = principal("ana@jdh.com.co")
    luis = principal("luis@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    world.areas.area("abastecimiento", (luis.user_id, "acumulado-alzas"))
    world.repository.routes[ALZA] = Routing(True, ("comercial", "abastecimiento"))
    for person, endpoint in ((ana, "https://push/ana"), (luis, "https://push/luis")):
        employee = world.directory.employee(user_id=person.user_id)
        world.repository.subs[endpoint] = PushSubscription(uuid4(), employee, endpoint, "k", "a")

    await _notify(world)

    assert sorted((endpoint, payload["href"]) for endpoint, payload in world.push.sent) == [
        ("https://push/ana", "/comercial/maestros/productos?vista=alzas"),
        ("https://push/luis", "/abastecimiento/acumulado-alzas"),
    ]


async def test_each_bell_shows_its_own_and_a_removed_notice_never_comes_back(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.directory.employee(user_id=ana.user_id)
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    await _notify(world)
    await world.service.ingest(
        IngestCommand(
            source=Source.NOTICIA,
            source_id="doc-1",
            title="Nueva política",
            idempotency_key="doc-1:1",
            audience_type=AudienceType.TODOS,
        )
    )

    assert (await world.service.feed(ana)).total == 2
    workspace = await world.service.feed(ana, scope=Scope.WORKSPACE)
    general = await world.service.feed(ana, scope=Scope.GENERAL)
    assert [i.notification.source for i in workspace.items] == [Source.PLATAFORMA]
    assert [i.notification.source for i in general.items] == [Source.NOTICIA]
    assert await world.service.unread_count(ana, Scope.WORKSPACE) == 1

    # Marking one bell as read leaves the other alone.
    await world.service.mark_read(ana, None, Scope.WORKSPACE)
    assert await world.service.unread_count(ana, Scope.GENERAL) == 1

    # Removing every read one only takes the read ones.
    assert await world.service.dismiss(ana, None) == 1
    assert (await world.service.feed(ana)).total == 1
    news = general.items[0].notification.id
    other = principal("otro@jdh.com.co")
    assert await world.service.dismiss(other, news) == 0
    assert await world.service.dismiss(ana, news) == 1
    assert (await world.service.feed(ana)).total == 0
    assert await world.service.unread_count(ana) == 0
