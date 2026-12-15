"""Opt-in: the notifications repository on PostgreSQL, migrated to head (0120).

Runs with ``COSTS_TEST_DATABASE_URL`` (never the shared database). The test creates its own
users, employee, notifications and routing, and removes them at the end.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.infrastructure.database import Database
from app.modules.notifications.domain.entities import (
    AudienceType,
    Notification,
    Person,
    Recipient,
    Routing,
    Source,
    Status,
    Trigger,
)
from app.modules.notifications.infrastructure.repository import SqlAlchemyNotificationRepository

pytestmark = pytest.mark.skipif(
    not os.getenv("COSTS_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)
WORKSPACE = (Source.PLATAFORMA, Source.PQRSF)
GENERAL = (Source.NOTICIA, Source.EVENTO, Source.CERTIFICADO)


async def _scalar(database: Database, sql: str, **params):
    async with database.session_factory() as session:
        value = (await session.execute(text(sql), params)).scalar()
        await session.commit()
        return value


async def _user(database: Database, tag: str):
    return await _scalar(
        database,
        "INSERT INTO users (id, tenant_id, entra_object_id, name, email, role_id, created_at, "
        "updated_at) SELECT gen_random_uuid(), 'test', :oid, :name, :email, id, now(), now() "
        "FROM roles WHERE code = 'user' RETURNING id",
        oid=tag,
        name=f"Prueba {tag}",
        email=f"{tag}@jdh.com.co",
    )


def _notice(source: Source, key: str, type_key: str | None = None) -> Notification:
    return Notification(
        id=uuid.uuid4(),
        source=source,
        source_id=type_key or "doc",
        title=f"Aviso {key}",
        idempotency_key=key,
        audience_type=AudienceType.USUARIOS if type_key else AudienceType.TODOS,
        status=Status.ENVIADA,
        trigger=Trigger.PUBLICACION,
        sent_at=NOW,
        type_key=type_key,
        data={"productos": 3} if type_key else None,
    )


@pytest.fixture
async def world():
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    tag = uuid.uuid4().hex[:8]
    ana = await _user(database, f"ana-{tag}")
    guest = await _user(database, f"guest-{tag}")
    employee = await _scalar(
        database,
        "INSERT INTO directory_employees (id, full_name, user_id, entra_object_id) "
        "VALUES (gen_random_uuid(), :name, :user, :oid) RETURNING id",
        name=f"Ana {tag}",
        user=ana,
        oid=f"ana-{tag}",
    )
    comercial = await _scalar(database, "SELECT id FROM areas WHERE slug = 'comercial'")
    type_key = f"prueba.{tag}"
    yield {
        "database": database,
        "repository": SqlAlchemyNotificationRepository(database),
        "ana": Person(ana, employee),
        "guest": Person(guest, None),
        "comercial": comercial,
        "type_key": type_key,
        "tag": tag,
    }
    async with database.session_factory() as session:
        await session.execute(
            text("DELETE FROM notifications WHERE idempotency_key LIKE :t"), {"t": f"%{tag}%"}
        )
        await session.execute(
            text("DELETE FROM notification_type_settings WHERE type_key = :k"), {"k": type_key}
        )
        await session.execute(
            text("DELETE FROM directory_employees WHERE id = :e"), {"e": employee}
        )
        await session.execute(
            text("DELETE FROM users WHERE id IN (:a, :g)"), {"a": ana, "g": guest}
        )
        await session.commit()
    await database.dispose()


async def test_both_bells_by_user_or_employee_and_removal(world) -> None:
    repository = world["repository"]
    ana, guest, tag = world["ana"], world["guest"], world["tag"]
    platform = await repository.create(_notice(Source.PLATAFORMA, f"alza-{tag}", "costos.x"))
    news = await repository.create(_notice(Source.NOTICIA, f"news-{tag}"))
    rows = [
        Recipient(
            ana.user_id, ana.employee_id, world["comercial"], "/comercial/maestros/productos"
        ),
        Recipient(guest.user_id, None, world["comercial"], "/comercial/acumulado-alzas"),
    ]

    assert await repository.add_user_recipients(platform.id, rows) == 2
    assert await repository.add_user_recipients(platform.id, rows) == 0
    assert await repository.add_recipients(news.id, [ana.employee_id]) == 1

    items, total, unread = await repository.feed(ana, None, False, 0, 10)
    assert (total, unread) == (2, 2)
    workspace, _, _ = await repository.feed(ana, WORKSPACE, False, 0, 10)
    assert [i.notification.id for i in workspace] == [platform.id]
    assert workspace[0].href == "/comercial/maestros/productos"
    assert workspace[0].notification.type_key == "costos.x"
    assert workspace[0].notification.data == {"productos": 3}
    general, _, _ = await repository.feed(ana, GENERAL, False, 0, 10)
    assert [i.notification.id for i in general] == [news.id]
    assert general[0].href == general[0].notification.href
    # A user without an employee has the platform notice, not Strapi's.
    guest_items, guest_total, _ = await repository.feed(guest, None, False, 0, 10)
    assert guest_total == 1 and guest_items[0].href == "/comercial/acumulado-alzas"

    assert await repository.unread_by_source(ana) == {Source.PLATAFORMA: 1, Source.NOTICIA: 1}
    assert await repository.unread_by_source(guest) == {Source.PLATAFORMA: 1}
    await repository.mark_read(ana, None, WORKSPACE, NOW)
    assert await repository.unread_by_source(ana) == {Source.NOTICIA: 1}
    assert (await repository.feed(ana, None, True, 0, 10))[1] == 1
    assert await repository.dismiss(ana, None, None, NOW) == 1
    assert await repository.dismiss(guest, news.id, None, NOW) == 0
    assert await repository.dismiss(ana, news.id, GENERAL, NOW) == 1
    assert (await repository.feed(ana, None, False, 0, 10))[1] == 0
    assert (await repository.feed(guest, None, False, 0, 10))[1] == 1
    assert await repository.recipients(platform.id) == [ana.employee_id]


async def test_received_is_the_notice_only_while_it_is_in_the_bell(world) -> None:
    repository = world["repository"]
    ana, guest, tag = world["ana"], world["guest"], world["tag"]
    notice = await repository.create(_notice(Source.PLATAFORMA, f"test-{tag}", "ti.prueba"))
    await repository.add_user_recipients(notice.id, [Recipient(ana.user_id, ana.employee_id)])

    assert (await repository.received(ana, notice.id)).data == {"productos": 3}
    # Reached by employee alone (the user id of another session).
    assert await repository.received(ana.__class__(guest.user_id, ana.employee_id), notice.id)
    assert await repository.received(guest, notice.id) is None
    await repository.dismiss(ana, notice.id, None, NOW)
    assert await repository.received(ana, notice.id) is None


async def test_emptying_and_the_purge(world) -> None:
    repository, database = world["repository"], world["database"]
    ana, guest, tag = world["ana"], world["guest"], world["tag"]
    unread = await repository.create(_notice(Source.PLATAFORMA, f"u-{tag}", "ti.prueba"))
    removed = await repository.create(_notice(Source.PLATAFORMA, f"r-{tag}", "ti.prueba"))
    for notice in (unread, removed):
        await repository.add_user_recipients(notice.id, [Recipient(ana.user_id, ana.employee_id)])
    await repository.add_user_recipients(removed.id, [Recipient(guest.user_id)])

    # Emptying the bell takes the unread ones too.
    assert await repository.dismiss(guest, None, WORKSPACE, NOW) == 0
    assert await repository.dismiss(guest, None, WORKSPACE, NOW, include_unread=True) == 1
    await repository.dismiss(ana, removed.id, None, NOW)
    # Make them a day old so the grace lets the orphan go.
    await _scalar(
        database,
        "UPDATE notifications SET created_at = now() - interval '2 days' "
        "WHERE idempotency_key IN (:u, :r) RETURNING id",
        u=f"u-{tag}",
        r=f"r-{tag}",
    )

    now = datetime.now(UTC)
    rows, gone = await repository.purge(now - timedelta(days=30), now - timedelta(days=1))

    assert rows >= 2 and removed.id in {n.id for n in gone}
    assert unread.id not in {n.id for n in gone}
    assert (await repository.feed(ana, None, False, 0, 10))[1] == 1


async def test_routing_is_none_until_ti_chooses(world) -> None:
    repository, database, key = world["repository"], world["database"], world["type_key"]

    assert await repository.routing(key) is None
    await _scalar(
        database,
        "INSERT INTO notification_type_settings (type_key, is_enabled) VALUES (:k, false) "
        "RETURNING type_key",
        k=key,
    )
    assert await repository.routing(key) == Routing(False, ())
    await _scalar(
        database,
        "INSERT INTO notification_routes (id, type_key, area_id) "
        "VALUES (gen_random_uuid(), :k, :a) RETURNING id",
        k=key,
        a=world["comercial"],
    )
    assert await repository.routing(key) == Routing(False, ("comercial",))
