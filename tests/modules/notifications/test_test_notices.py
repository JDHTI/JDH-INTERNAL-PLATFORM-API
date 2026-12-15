"""TI's test notices: one area, a message and an optional attachment (temporary)."""

from __future__ import annotations

import uuid

import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.notifications.application.service import Upload, attachment_key
from app.modules.notifications.domain.entities import Scope
from tests.modules.fakes import principal

ADMIN = principal("ti@jdh.com.co", admin=True)
PDF = b"%PDF-1.7 prueba"


async def test_a_test_notice_reaches_the_whole_area_and_the_sender(world) -> None:
    ana, luis = uuid.uuid4(), uuid.uuid4()
    area_id = world.areas.area("comercial", (ana, None), (luis, None))

    result = await world.service.send_test(ADMIN, "comercial", "Prueba", "Hola, comercial")

    assert result.recipients == 3 and result.area_slugs == ("comercial",)
    assert world.areas.calls == [("comercial", ())]
    notification = world.repository.notifications[result.id]
    assert notification.type_key == "ti.prueba" and notification.summary == "Hola, comercial"
    assert notification.data == {"prueba": True, "area": "comercial"}
    rows = {row.user_id: row for row in world.repository.rows}
    assert rows[ana].area_id == area_id and rows[ana].href == "/comercial"
    # The sender is not a member: no area, the same page.
    assert rows[ADMIN.user_id].area_id is None
    feed = await world.service.feed(principal(user_id=ana), scope=Scope.WORKSPACE)
    assert feed.total == 1 and feed.items[0].notification.title == "Prueba"
    assert [m["type"] for m in world.channel.to(luis)] == ["notification.created"]


async def test_the_sender_may_leave_themselves_out(world) -> None:
    ana = uuid.uuid4()
    world.areas.area("comercial", (ana, None))

    result = await world.service.send_test(ADMIN, "comercial", "Prueba", "Hola", include_me=False)

    assert result.recipients == 1
    assert [row.user_id for row in world.repository.rows] == [ana]


async def test_the_attachment_is_kept_and_only_its_recipients_download_it(world) -> None:
    ana = uuid.uuid4()
    world.areas.area("comercial", (ana, None))

    result = await world.service.send_test(
        ADMIN, "comercial", "Prueba", "Con adjunto", Upload("circular.pdf", PDF)
    )

    notification = world.repository.notifications[result.id]
    assert notification.data["adjunto"] == {
        "nombre": "circular.pdf",
        "tipo": "application/pdf",
        "tamano": len(PDF),
    }
    assert world.storage.objects[attachment_key(result.id)] == (PDF, "application/pdf")
    found = await world.service.attachment(principal(user_id=ana), result.id)
    assert (found.name, found.content_type, found.content) == (
        "circular.pdf",
        "application/pdf",
        PDF,
    )
    with pytest.raises(NotFoundError):
        await world.service.attachment(principal(), result.id)
    # Removed from the bell, it is no longer theirs.
    await world.service.dismiss(principal(user_id=ana), result.id)
    with pytest.raises(NotFoundError):
        await world.service.attachment(principal(user_id=ana), result.id)


async def test_a_notice_without_attachment_has_nothing_to_download(world) -> None:
    world.areas.area("comercial")
    result = await world.service.send_test(ADMIN, "comercial", "Prueba", "Sin adjunto")

    with pytest.raises(NotFoundError):
        await world.service.attachment(ADMIN, result.id)


async def test_a_refused_attachment_sends_nothing(world) -> None:
    world.areas.area("comercial", (uuid.uuid4(), None))

    with pytest.raises(InvalidInputError, match="no permitido"):
        await world.service.send_test(
            ADMIN, "comercial", "Prueba", "Hola", Upload("virus.exe", b"MZ")
        )
    with pytest.raises(InvalidInputError, match="extensión"):
        await world.service.send_test(
            ADMIN, "comercial", "Prueba", "Hola", Upload("falso.pdf", b"nada")
        )

    assert world.repository.notifications == {} and world.storage.objects == {}


async def test_only_an_administrator_sends_them_to_an_existing_area(world) -> None:
    world.areas.area("comercial")

    with pytest.raises(ForbiddenError):
        await world.service.send_test(principal(), "comercial", "Prueba", "Hola")
    with pytest.raises(NotFoundError):
        await world.service.send_test(ADMIN, "no-existe", "Prueba", "Hola")
    with pytest.raises(InvalidInputError, match="título"):
        await world.service.send_test(ADMIN, "comercial", "  ", "Hola")
    # An empty area and the sender left out: nobody to send it to.
    with pytest.raises(InvalidInputError, match="personas"):
        await world.service.send_test(ADMIN, "comercial", "Prueba", "Hola", include_me=False)
