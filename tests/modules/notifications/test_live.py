"""Live bells: what the service tells the open sockets, and the channel's limits."""

from __future__ import annotations

import pytest

from app.modules.notifications.application.live import TooManyConnections, user_topic
from app.modules.notifications.domain.entities import (
    AudienceType,
    IngestCommand,
    Routing,
    Scope,
    Source,
)
from tests.modules.fakes import principal

ALZA = "costos.alza-aprobada"


async def test_a_new_notice_reaches_each_person_with_their_own_page(world) -> None:
    ana = principal("ana@jdh.com.co")
    luis = principal("luis@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    world.areas.area("abastecimiento", (luis.user_id, "acumulado-alzas"))
    world.repository.routes[ALZA] = Routing(True, ("comercial", "abastecimiento"))

    result = await world.service.notify(
        ALZA, key="alza:1", title="Alza de precios", summary="3 productos", data={"n": 3}
    )

    [to_ana] = world.channel.to(ana.user_id)
    [to_luis] = world.channel.to(luis.user_id)
    assert to_ana["type"] == "notification.created"
    notice = to_ana["notification"]
    assert notice["id"] == str(result.id) and notice["leida"] is False
    assert notice["href"] == "/comercial/maestros/productos?vista=alzas"
    assert (notice["fuente"], notice["tipo"], notice["datos"]) == ("PLATAFORMA", ALZA, {"n": 3})
    assert to_luis["notification"]["href"] == "/abastecimiento/acumulado-alzas"
    # The event carries what the feed shows.
    [item] = (await world.service.feed(ana)).items
    assert item.href == notice["href"] and item.notification.title == notice["titulo"]

    # A repeat stores nothing and tells nobody.
    await world.service.notify(ALZA, key="alza:1", title="Alza de precios")
    assert len(world.channel.published) == 2


async def test_ring_is_live_too(world) -> None:
    ana = principal("ana@jdh.com.co")

    await world.service.ring([ana.user_id], "pqrsf:1", "Novedad", "Escribió", "/calidad/pqrsf/1")

    [event] = world.channel.to(ana.user_id)
    assert event["notification"]["fuente"] == "PQRSF"
    assert event["notification"]["href"] == "/calidad/pqrsf/1"


async def test_reading_or_removing_in_one_tab_tells_the_others(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    created = await world.service.notify(ALZA, key="alza:1", title="Alza")

    await world.service.mark_read(ana, created.id)
    await world.service.mark_read(ana, None, Scope.WORKSPACE)
    await world.service.dismiss(ana, None, Scope.WORKSPACE)
    await world.service.dismiss(ana, created.id)  # already removed: nothing to tell

    events = [(e["type"], e["id"], e["ambito"]) for e in world.channel.to(ana.user_id)[1:]]
    assert events == [
        ("notification.read", str(created.id), None),
        ("notification.read", None, "workspace"),
        ("notification.dismissed", None, "workspace"),
    ]


async def test_a_down_channel_never_breaks_the_notice(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    world.channel.failing.add(user_topic(ana.user_id))

    result = await world.service.notify(ALZA, key="alza:1", title="Alza")
    await world.service.mark_read(ana, result.id)

    assert result.recipients == 1
    assert (await world.service.feed(ana)).items[0].read is True


async def test_unread_counts_per_bell(world) -> None:
    ana = principal("ana@jdh.com.co")
    world.directory.employee(user_id=ana.user_id)
    world.areas.area("comercial", (ana.user_id, "productos-alzas"))
    await world.service.notify(ALZA, key="alza:1", title="Alza")
    await world.service.ring([ana.user_id], "pqrsf:1", "Novedad", "", "/x")
    await world.service.ingest(
        IngestCommand(
            source=Source.NOTICIA,
            source_id="doc",
            title="Noticia",
            idempotency_key="doc:1",
            audience_type=AudienceType.TODOS,
        )
    )

    assert await world.service.unread_counts(ana) == {Scope.WORKSPACE: 2, Scope.GENERAL: 1}
    assert await world.service.unread_counts(principal("otro@jdh.com.co")) == {
        Scope.WORKSPACE: 0,
        Scope.GENERAL: 0,
    }


async def test_each_user_holds_a_limited_number_of_sockets(world) -> None:
    ana = principal("ana@jdh.com.co")
    live = world.live

    async with live.connect(ana.user_id), live.connect(ana.user_id):
        assert live.open_sockets(ana.user_id) == 2
        with pytest.raises(TooManyConnections):
            async with live.connect(ana.user_id):
                pass
        # Another user is not affected.
        async with live.connect(principal("luis@jdh.com.co").user_id):
            pass
    assert live.open_sockets(ana.user_id) == 0

    async with live.connect(ana.user_id) as subscription:
        await live.publish([ana.user_id], {"type": "notification.read", "id": None})
        assert (await subscription.get())["type"] == "notification.read"
