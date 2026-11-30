"""Opt-in: the training repository on PostgreSQL, migrated to head (0098 seeds the routes).

Runs with ``COSTS_TEST_DATABASE_URL`` (never the shared database). The test creates its own
user, folder, document and route, and removes them at the end.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.directory.infrastructure.repository import SqlAlchemyDirectoryRepository
from app.modules.documents.infrastructure.repository import SqlAlchemyDocumentRepository
from app.modules.training.domain.entities import DOCUMENTO, ENLACE, SIG, QuizQuestion
from app.modules.training.domain.ports import StepFields
from app.modules.training.infrastructure.repository import SqlAlchemyTrainingRepository

pytestmark = pytest.mark.skipif(
    not os.getenv("COSTS_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)


async def _scalar(database: Database, sql: str, **params):
    async with database.session_factory() as session:
        value = (await session.execute(text(sql), params)).scalar()
        await session.commit()
        return value


async def _execute(database: Database, sql: str, **params) -> None:
    async with database.session_factory() as session:
        await session.execute(text(sql), params)
        await session.commit()


@pytest.fixture
async def world():
    database = Database(os.environ["COSTS_TEST_DATABASE_URL"])
    tag = uuid.uuid4().hex[:8]
    comercial = await _scalar(database, "SELECT id FROM areas WHERE slug = 'comercial'")
    call_center = await _scalar(database, "SELECT id FROM areas WHERE slug = 'call-center'")
    role = await _scalar(
        database, "SELECT id FROM area_roles WHERE area_id = :a LIMIT 1", a=call_center
    )
    user = await _scalar(
        database,
        "INSERT INTO users (id, tenant_id, entra_object_id, name, email, role_id, created_at, "
        "updated_at) SELECT gen_random_uuid(), 'test', :oid, :name, :email, id, now(), now() "
        "FROM roles WHERE code = 'user' RETURNING id",
        oid=tag,
        name=f"Prueba {tag}",
        email=f"{tag}@jdh.com.co",
    )
    folder = await _scalar(
        database,
        "INSERT INTO document_folders (id, area_id, name, created_by) "
        "VALUES (gen_random_uuid(), :a, :n, 'test') RETURNING id",
        a=comercial,
        n=f"Formación {tag}",
    )
    document = uuid.uuid4()
    await _execute(
        database,
        "INSERT INTO documents (id, area_id, folder_id, name, original_filename, extension, "
        "content_type, size_bytes, checksum_sha256, storage_key, uploaded_by) VALUES "
        "(:id, :a, :f, 'Política', 'Política', 'pdf', 'application/pdf', 10, :sum, :key, 't')",
        id=document,
        a=comercial,
        f=folder,
        sum="0" * 64,
        key=f"test/{tag}.pdf",
    )
    yield {
        "database": database,
        "repository": SqlAlchemyTrainingRepository(database),
        "documents": SqlAlchemyDocumentRepository(database),
        "tag": tag,
        "comercial": comercial,
        "call_center": call_center,
        "role": role,
        "user": user,
        "document": document,
    }
    for sql in (
        "DELETE FROM training_attempts WHERE user_id = :u",
        "DELETE FROM training_attendance WHERE user_id = :u",
        "DELETE FROM training_routes WHERE slug LIKE :slug",
        "DELETE FROM documents WHERE id = :d",
        "DELETE FROM document_folders WHERE id = :f",
        "DELETE FROM users WHERE id = :u",
    ):
        await _execute(database, sql, u=user, slug=f"prueba-{tag}%", d=document, f=folder)
    await database.dispose()


async def test_the_migration_seeds_the_general_route_and_the_shells(world) -> None:
    repository = world["repository"]

    general = await repository.general_route()
    shells = await repository.routes_of_area(world["comercial"])

    assert general.slug == "induccion-general" and general.published and general.is_general
    assert [s.sig_modulo for _, s in general.steps()] == ["cultura", "gestion", "sst-cumplimiento"]
    assert {s.kind for _, s in general.steps()} == {SIG}
    shell = next(r for r in shells if r.slug == "comercial-call-center")
    assert not shell.published
    assert set(shell.audience_area_ids) == {world["comercial"], world["call_center"]}
    assert [(s.title, s.for_everyone, s.role_ids) for s in shell.sections] == [
        ("Políticas comerciales", True, []),
        ("Especialistas comerciales", False, []),
    ]


async def test_a_route_is_built_attended_and_protected(world) -> None:
    repository, tag, user = world["repository"], world["tag"], world["user"]
    route_id = await repository.create_route(
        f"prueba-{tag}",
        "Prueba",
        None,
        world["comercial"],
        [world["comercial"], world["call_center"]],
        "t",
    )
    first = await repository.add_section(route_id, "Políticas", True, [])
    second = await repository.add_section(route_id, "Especialistas", False, [world["role"]])
    document_step = await repository.add_step(
        first, StepFields(DOCUMENTO, "Política", None, world["document"], None)
    )
    link_step = await repository.add_step(
        second, StepFields(ENLACE, "Portal", "Ver", None, "https://x.co")
    )
    await repository.replace_quiz(link_step, 80, [QuizQuestion("¿?", ["a", "b"], 1)])
    await repository.order_sections(route_id, [second, first])

    route = await repository.get_route(route_id)
    assert [s.title for s in route.sections] == ["Especialistas", "Políticas"]
    assert route.sections[0].role_ids == [world["role"]]
    link = route.sections[0].steps[0]
    assert (link.passing_score, link.questions[0].options, link.questions[0].correct_index) == (
        80,
        ["a", "b"],
        1,
    )
    assert await repository.route_of_step(document_step) == route_id
    assert await repository.route_of_section(first) == route_id
    assert await repository.slug_taken(f"prueba-{tag}")

    # The Documentos module refuses to delete a document a step uses, before touching S3.
    assert await world["documents"].document_in_use(world["document"])
    with pytest.raises(ConflictError):
        await world["documents"].delete_document(world["document"])

    once = await repository.confirm_attendance(user, document_step)
    again = await repository.confirm_attendance(user, document_step)
    assert once == again
    await repository.confirm_attendance(user, link_step)
    await repository.add_attempt(user, link_step, [0], 0, False, 0, 1)
    await repository.add_attempt(user, link_step, [1], 100, True, 1, 1)
    attempts = await repository.attempts_of(user, [link_step])
    assert [a.score for a in attempts] == [100, 0]
    assert await repository.attendance_counts([document_step, link_step]) == {
        document_step: 1,
        link_step: 1,
    }
    assert len(await repository.step_attendance([document_step, link_step])) == 2
    assert [a.score for a in await repository.step_attempts([link_step])] == [0, 100]

    with pytest.raises(ConflictError):
        await repository.delete_step(document_step)
    with pytest.raises(ConflictError):
        await repository.delete_section(first)
    with pytest.raises(ConflictError):
        await repository.delete_route(route_id)

    await repository.update_route(
        route_id, "Prueba 2", "Desc", True, [world["comercial"]], {second: []}
    )
    route = await repository.get_route(route_id)
    assert (route.title, route.published, route.audience_area_ids) == (
        "Prueba 2",
        True,
        [world["comercial"]],
    )
    assert route.sections[0].role_ids == []

    await _execute(world["database"], "DELETE FROM training_attempts WHERE user_id = :u", u=user)
    await _execute(world["database"], "DELETE FROM training_attendance WHERE user_id = :u", u=user)
    await repository.delete_step(document_step)
    assert (await repository.get_route(route_id)).sections[1].steps == []
    assert not await world["documents"].document_in_use(world["document"])
    await repository.delete_route(route_id)
    assert await repository.get_route(route_id) is None


async def test_hire_dates_leave_out_users_without_an_employee(world) -> None:
    directory = SqlAlchemyDirectoryRepository(world["database"])

    assert await directory.hire_dates_by_user([world["user"]]) == {}
    assert await directory.hire_dates_by_user([]) == {}


async def test_direct_assignments_are_idempotent_and_counted(world) -> None:
    repository, tag, user = world["repository"], world["tag"], world["user"]
    route_id = await repository.create_route(
        f"prueba-{tag}-directa", "Prueba directa", None, world["comercial"], [], "t"
    )

    await repository.assign(route_id, [user, user], "jefe@jdh.com.co")
    await repository.assign(route_id, [user], "otro@jdh.com.co")

    assignments = await repository.assignments(route_id)
    assert [(a.user_id, a.assigned_by) for a in assignments] == [(user, "jefe@jdh.com.co")]
    assert await repository.routes_assigned_to(user) == {route_id}
    assert await repository.assignment_counts([route_id]) == {route_id: 1}
    await repository.unassign(route_id, user)
    await repository.unassign(route_id, user)
    assert await repository.assignments(route_id) == []
    assert await repository.assignment_counts([route_id]) == {}
    await repository.assign(route_id, [user], "jefe@jdh.com.co")
    # Deleting the route takes its assignments with it.
    await repository.delete_route(route_id)
    assert await repository.routes_assigned_to(user) == set()
