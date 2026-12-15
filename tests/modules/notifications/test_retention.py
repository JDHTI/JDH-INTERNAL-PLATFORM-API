"""How long a notice stays: emptying a bell and the daily purge (2026-12-14)."""

from __future__ import annotations

import uuid
from datetime import timedelta

from app.modules.notifications.application.service import Upload, attachment_key
from app.modules.notifications.domain.entities import AudienceType, IngestCommand, Scope, Source
from tests.modules.fakes import principal

ADMIN = principal("ti@jdh.com.co", admin=True)


async def _two_notices(world, ana):
    world.areas.area("comercial", (ana.user_id, None))
    first = await world.service.send_test(ADMIN, "comercial", "Uno", "Hola", include_me=False)
    second = await world.service.send_test(ADMIN, "comercial", "Dos", "Hola", include_me=False)
    return first.id, second.id


async def test_emptying_a_bell_takes_the_unread_ones_too(world) -> None:
    ana = principal()
    first, _ = await _two_notices(world, ana)
    await world.service.mark_read(ana, first)

    # Without ``todas`` only the read one goes.
    assert await world.service.dismiss(ana, None, Scope.WORKSPACE) == 1
    assert (await world.service.feed(ana)).total == 1
    assert world.channel.to(ana.user_id)[-1] == {
        "type": "notification.dismissed",
        "id": None,
        "ambito": "workspace",
    }

    assert await world.service.dismiss(ana, None, Scope.WORKSPACE, include_unread=True) == 1
    assert (await world.service.feed(ana)).total == 0
    assert world.channel.to(ana.user_id)[-1]["todas"] is True


async def test_the_purge_deletes_removed_and_expired_rows_and_orphan_notices(world) -> None:
    ana, luis = principal(), principal()
    world.areas.area("comercial", (ana.user_id, None), (luis.user_id, None))
    kept = await world.service.send_test(ADMIN, "comercial", "Sin leer", "Hola", include_me=False)
    gone = await world.service.send_test(
        ADMIN, "comercial", "Adjunto", "Hola", Upload("c.pdf", b"%PDF-1"), include_me=False
    )
    # Ana removes the notice with the attachment; Luis read it 31 days ago.
    await world.service.dismiss(ana, gone.id)
    world.now = world.now - timedelta(days=31)
    await world.service.mark_read(luis, gone.id)
    world.now = world.now + timedelta(days=31, hours=1)
    # Read yesterday: it stays.
    await world.service.mark_read(luis, kept.id)

    # The notice was created an hour ago: the grace keeps it while its recipients go.
    first = await world.service.purge()
    world.now = world.now + timedelta(days=1)
    second = await world.service.purge()

    assert first == {"destinatarios": 2, "notificaciones": 0, "adjuntos": 0}
    assert second == {"destinatarios": 0, "notificaciones": 1, "adjuntos": 1}
    assert gone.id not in world.repository.notifications
    assert attachment_key(gone.id) not in world.storage.objects
    # The unread notice and the recently read one stay.
    assert (await world.service.feed(ana)).total == 1
    assert (await world.service.feed(luis)).total == 1
    assert kept.id in world.repository.notifications


async def test_a_scheduled_notice_waits_for_its_time(world) -> None:
    scheduled = await world.service.ingest(
        IngestCommand(
            source=Source.NOTICIA,
            source_id="n-1",
            title="Mañana",
            idempotency_key=f"n-1:{uuid.uuid4()}",
            audience_type=AudienceType.TODOS,
            scheduled_for=world.now + timedelta(days=5),
        )
    )
    world.now = world.now + timedelta(days=3)

    assert (await world.service.purge())["notificaciones"] == 0
    assert scheduled.id in world.repository.notifications
