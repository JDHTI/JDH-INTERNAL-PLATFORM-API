"""Rutas de formación over HTTP with the real permission gates.

Comercial owns «Comercial y Call Center»: its audience is comercial + call-center. The
executive's role sees the specialists' section; the call center operator only the section for
everyone. Nobody here holds the ``documentos`` permission.
"""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.training.application.learning import TrainingLearnerService
from app.modules.training.application.management import TrainingManagementService
from app.modules.training.infrastructure.adapters import AreaRepositoryDirectory
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.training.fakes import FakeDocuments, FakePeople, FakeTrainingRepository

REAL_PERMISSION_GATES = True
ME = "/api/v1/training"
COMERCIAL = "/api/v1/areas/comercial/training"
TI = "/api/v1/areas/ti/training"


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.area_repository = FakeAreaRepository()
        # Roles start without grants, as the real repository leaves them.
        self.area_repository.default_grants = None
        self.areas = AreaService(self.area_repository, self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        self.caller = self.admin
        for slug, name in (
            ("comercial", "Comercial"),
            ("call-center", "Call Center"),
            ("ti", "TI"),
        ):
            self.run(self.areas.create_area(CreateAreaCommand(slug=slug, name=name), self.admin))
        self.area_ids = {
            slug: self.run(self.area_repository.get_by_slug(slug)).id
            for slug in ("comercial", "call-center", "ti")
        }
        self.roles: dict[str, object] = {}
        self.manager = self.member("jefe@jdh.com.co", "comercial", "Jefe", "manage")
        self.reader = self.member("lector@jdh.com.co", "comercial", "Lector", "read")
        self.executive = self.member("ejecutivo@jdh.com.co", "comercial", "Ejecutivo comercial")
        self.operator = self.member("operador@jdh.com.co", "call-center", "Operador")
        self.ti_manager = self.member("ti@jdh.com.co", "ti", "Analista TI", "manage")
        self.repository = FakeTrainingRepository()
        self.documents = FakeDocuments()
        self.documents.slugs = dict(self.area_ids)
        self.people = FakePeople(self.directory)
        self.people.hired[self.executive.user_id] = date(2026, 11, 2)

    def run(self, coroutine):
        return asyncio.run(coroutine)

    def member(self, email: str, area: str, role_name: str, action: str | None = None):
        person = self.directory.sign_in(email)
        role = self.run(self.areas.create_role(area, role_name, self.admin))
        grants = [("rutas-formacion", action)] if action else []
        self.run(self.areas.set_role_permissions(area, role.id, grants, self.admin))
        self.run(self.areas.add_member(area, email, role.id, self.admin))
        self.roles[role_name] = role
        return person


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def client(world):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    directory = AreaRepositoryDirectory(world.area_repository)
    learner = TrainingLearnerService(world.repository, directory, world.documents)
    manager = TrainingManagementService(
        world.repository, world.areas, directory, world.documents, world.people
    )
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.training_learner_service.override(learner),
        v1.training_management_service.override(manager),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def build_route(client, world) -> dict:
    """Comercial's manager builds and publishes the route; returns its detail."""

    world.caller = world.manager
    document = world.documents.add(world.area_ids["comercial"], "Política comercial.pdf")
    created = client.post(
        f"{COMERCIAL}/routes",
        json={"title": "Comercial y Call Center", "audience_area_slugs": ["call-center"]},
    )
    assert created.status_code == 201, created.text
    route = created.json()
    policies = client.post(
        f"{COMERCIAL}/routes/{route['id']}/sections",
        json={"title": "Políticas comerciales", "for_everyone": True},
    ).json()["sections"][0]
    executive_role = str(world.roles["Ejecutivo comercial"].id)
    detail = client.post(
        f"{COMERCIAL}/routes/{route['id']}/sections",
        json={"title": "Especialistas comerciales", "role_ids": [executive_role]},
    ).json()
    specialists = detail["sections"][1]
    client.post(
        f"{COMERCIAL}/sections/{policies['id']}/steps",
        json={"kind": "documento", "title": "Política", "document_id": str(document.id)},
    )
    detail = client.post(
        f"{COMERCIAL}/sections/{specialists['id']}/steps",
        json={"kind": "enlace", "title": "Portafolio", "url": "https://intranet.jdh.local/p"},
    ).json()
    quiz_step = detail["sections"][1]["steps"][0]["id"]
    quiz = client.put(
        f"{COMERCIAL}/steps/{quiz_step}/quiz",
        json={
            "passing_score": 100,
            "questions": [
                {"text": "¿Plazo?", "options": ["30", "60"], "correct_index": 1},
                {"text": "¿Canal?", "options": ["TAT", "Moderno", "Otro"], "correct_index": 0},
            ],
        },
    )
    assert quiz.status_code == 200, quiz.text
    published = client.patch(f"{COMERCIAL}/routes/{route['id']}", json={"published": True})
    assert published.status_code == 200, published.text
    return published.json()


def finish_general(client, world, person) -> None:
    world.caller = person
    general = client.get(f"{ME}/me").json()["general"]
    for step in general["sections"][0]["steps"]:
        assert client.post(f"{ME}/steps/{step['id']}/attendance").status_code == 200


# --- Management ---


def test_permissions_answer_false_instead_of_403(client, world) -> None:
    expected = {
        world.manager: (True, True),
        world.reader: (True, False),
        world.executive: (False, False),
        world.ti_manager: (False, False),
    }
    for person, (can_read, can_manage) in expected.items():
        world.caller = person
        response = client.get(f"{COMERCIAL}/permissions")
        assert response.status_code == 200
        assert response.json() == {"can_read": can_read, "can_manage": can_manage}


def test_reading_needs_read_on_the_area_and_writing_needs_manage(client, world) -> None:
    world.caller = world.executive
    assert client.get(f"{COMERCIAL}/routes").status_code == 403
    world.caller = world.ti_manager
    # The read gate passes (TI grants the module) but the area is Comercial's.
    assert client.get(f"{COMERCIAL}/routes").status_code == 403
    world.caller = world.reader
    assert client.get(f"{COMERCIAL}/routes").status_code == 200
    assert client.get(f"{COMERCIAL}/options").status_code == 200
    assert client.post(f"{COMERCIAL}/routes", json={"title": "X"}).status_code == 403


def test_the_owner_builds_a_route_and_other_areas_get_a_404(client, world) -> None:
    detail = build_route(client, world)

    assert detail["slug"] == "comercial-y-call-center" and detail["published"] is True
    assert [a["slug"] for a in detail["audience"]] == ["call-center", "comercial"]
    assert (detail["section_count"], detail["step_count"]) == (2, 2)
    specialists = detail["sections"][1]
    assert specialists["roles"] == [
        {
            "id": str(world.roles["Ejecutivo comercial"].id),
            "name": "Ejecutivo comercial",
            "area_slug": "comercial",
            "area_name": "Comercial",
        }
    ]
    assert specialists["steps"][0]["questions"][0]["correct_index"] == 1
    assert detail["sections"][0]["steps"][0]["document"]["extension"] == "pdf"
    listing = client.get(f"{COMERCIAL}/routes").json()
    # The general route never appears in management.
    assert [r["title"] for r in listing] == ["Comercial y Call Center"]

    world.caller = world.ti_manager
    assert client.get(f"{TI}/routes/{detail['id']}").status_code == 404
    assert (
        client.patch(f"{TI}/sections/{specialists['id']}", json={"title": "x"}).status_code == 404
    )
    world.caller = world.admin
    general_id = client.get(f"{ME}/me").json()["general"]["id"]
    assert client.get(f"{COMERCIAL}/routes/{general_id}").status_code == 404


def test_management_validates_roles_documents_links_and_orders(client, world) -> None:
    detail = build_route(client, world)
    route_id = detail["id"]
    first, second = (s["id"] for s in detail["sections"])
    ti_role = str(world.roles["Analista TI"].id)
    foreign = world.documents.add(world.area_ids["ti"], "Ajeno.pdf")

    bad_role = client.post(
        f"{COMERCIAL}/routes/{route_id}/sections", json={"title": "X", "role_ids": [ti_role]}
    )
    bad_document = client.post(
        f"{COMERCIAL}/sections/{first}/steps",
        json={"kind": "documento", "title": "X", "document_id": str(foreign.id)},
    )
    bad_link = client.post(
        f"{COMERCIAL}/sections/{first}/steps",
        json={"kind": "enlace", "title": "X", "url": "ftp://x.co"},
    )
    no_sig = client.post(f"{COMERCIAL}/sections/{first}/steps", json={"kind": "sig", "title": "X"})
    bad_order = client.put(f"{COMERCIAL}/routes/{route_id}/sections/order", json={"ids": [first]})
    reordered = client.put(
        f"{COMERCIAL}/routes/{route_id}/sections/order", json={"ids": [second, first]}
    )
    bad_quiz = client.put(
        f"{COMERCIAL}/steps/{detail['sections'][0]['steps'][0]['id']}/quiz",
        json={"passing_score": 80, "questions": []},
    )

    assert bad_role.status_code == 422
    assert bad_document.status_code == 422
    assert bad_link.status_code == 422
    assert no_sig.status_code == 422
    assert bad_order.status_code == 422
    assert [s["title"] for s in reordered.json()["sections"]] == [
        "Especialistas comerciales",
        "Políticas comerciales",
    ]
    assert bad_quiz.status_code == 422


def test_taking_an_area_out_of_the_audience_drops_its_roles(client, world) -> None:
    detail = build_route(client, world)
    section = detail["sections"][1]
    operator_role = str(world.roles["Operador"].id)
    executive_role = str(world.roles["Ejecutivo comercial"].id)
    client.patch(
        f"{COMERCIAL}/sections/{section['id']}", json={"role_ids": [executive_role, operator_role]}
    )

    narrowed = client.patch(f"{COMERCIAL}/routes/{detail['id']}", json={"audience_area_slugs": []})

    body = narrowed.json()
    # The owner area always stays in the audience.
    assert [a["slug"] for a in body["audience"]] == ["comercial"]
    assert [r["id"] for r in body["sections"][1]["roles"]] == [executive_role]


def test_nothing_with_attendance_is_deleted(client, world) -> None:
    detail = build_route(client, world)
    finish_general(client, world, world.operator)
    step_id = detail["sections"][0]["steps"][0]["id"]
    client.post(f"{ME}/steps/{step_id}/attendance")

    world.caller = world.manager
    assert client.delete(f"{COMERCIAL}/steps/{step_id}").status_code == 409
    assert client.delete(f"{COMERCIAL}/sections/{detail['sections'][0]['id']}").status_code == 409
    assert client.delete(f"{COMERCIAL}/routes/{detail['id']}").status_code == 409
    unpublished = client.patch(f"{COMERCIAL}/routes/{detail['id']}", json={"published": False})
    assert unpublished.json()["published"] is False
    assert unpublished.json()["sections"][0]["steps"][0]["attendance_count"] == 1
    # The section nobody attended goes, and the route without attendance too.
    removed = client.delete(f"{COMERCIAL}/sections/{detail['sections'][1]['id']}")
    assert removed.status_code == 200 and len(removed.json()["sections"]) == 1
    other = client.post(f"{COMERCIAL}/routes", json={"title": "Borrador"}).json()
    assert client.delete(f"{COMERCIAL}/routes/{other['id']}").status_code == 204


# --- Learner ---


def test_area_routes_wait_for_the_general_route(client, world) -> None:
    detail = build_route(client, world)
    world.caller = world.executive

    me = client.get(f"{ME}/me").json()
    route = me["routes"][0]
    step_id = route["sections"][0]["steps"][0]["id"]

    assert me["preview"] is False
    assert me["general"]["locked"] is False and me["general"]["total_steps"] == 3
    assert [s["status"] for s in me["general"]["sections"][0]["steps"]] == [
        "available",
        "locked",
        "locked",
    ]
    assert route["id"] == detail["id"] and route["locked"] is True
    assert route["owner_area"] == {"slug": "comercial", "name": "Comercial"}
    assert client.get(f"{ME}/steps/{step_id}").status_code == 409
    assert client.post(f"{ME}/steps/{step_id}/attendance").status_code == 409

    finish_general(client, world, world.executive)
    route = client.get(f"{ME}/me").json()["routes"][0]
    assert route["locked"] is False
    assert [s["status"] for sec in route["sections"] for s in sec["steps"]] == [
        "available",
        "locked",
    ]


def test_each_person_sees_only_their_sections(client, world) -> None:
    detail = build_route(client, world)
    specialists_step = detail["sections"][1]["steps"][0]["id"]

    world.caller = world.operator
    route = client.get(f"{ME}/me").json()["routes"][0]
    world.caller = world.ti_manager
    ti_routes = client.get(f"{ME}/me").json()["routes"]

    assert [s["title"] for s in route["sections"]] == ["Políticas comerciales"]
    assert route["total_steps"] == 1
    assert ti_routes == []
    world.caller = world.operator
    assert client.get(f"{ME}/steps/{specialists_step}").status_code == 404


def test_a_person_attends_takes_the_quiz_and_downloads_without_documentos(client, world) -> None:
    detail = build_route(client, world)
    document_step = detail["sections"][0]["steps"][0]["id"]
    quiz_step = detail["sections"][1]["steps"][0]["id"]
    finish_general(client, world, world.executive)

    link = client.get(f"{ME}/steps/{document_step}/download-url")
    assert link.status_code == 200, link.text
    assert link.json()["filename"] == "Política comercial.pdf"
    first = client.post(f"{ME}/steps/{document_step}/attendance").json()
    again = client.post(f"{ME}/steps/{document_step}/attendance").json()
    assert first["status"] == "completed" and again["attended_at"] == first["attended_at"]

    before = client.get(f"{ME}/steps/{quiz_step}").json()
    assert before["questions"] == [] and before["has_quiz"] is True
    assert before["passing_score"] == 100 and before["url"] == "https://intranet.jdh.local/p"
    assert before["previous_step_id"] == document_step and before["next_step_id"] is None
    assert before["route"]["id"] == detail["id"]
    assert (
        client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [1, 0]}).status_code == 409
    )
    assert client.get(f"{ME}/steps/{quiz_step}/download-url").status_code == 404

    attended = client.post(f"{ME}/steps/{quiz_step}/attendance").json()
    assert attended["status"] == "attended"
    shown = client.get(f"{ME}/steps/{quiz_step}").json()["questions"]
    assert [q["options"] for q in shown] == [["30", "60"], ["TAT", "Moderno", "Otro"]]
    assert all("correct_index" not in q for q in shown)

    assert client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [1]}).status_code == 422
    assert (
        client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [1, 5]}).status_code == 422
    )
    failed = client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [0, 0]})
    passed = client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [1, 0]})
    assert failed.status_code == 201
    assert (failed.json()["score"], failed.json()["passed"]) == (50, False)
    assert passed.json() == {**passed.json(), "score": 100, "passed": True, "correct_count": 2}
    assert "answers" not in passed.json()

    step = client.get(f"{ME}/steps/{quiz_step}").json()
    assert step["status"] == "completed" and step["best_score"] == 100
    assert [a["score"] for a in step["attempts"]] == [100, 50]
    route = client.get(f"{ME}/me").json()["routes"][0]
    assert (route["completed_steps"], route["total_steps"]) == (2, 2)


def test_an_unpublished_route_is_not_followed(client, world) -> None:
    detail = build_route(client, world)
    client.patch(f"{COMERCIAL}/routes/{detail['id']}", json={"published": False})
    finish_general(client, world, world.executive)

    assert client.get(f"{ME}/me").json()["routes"] == []
    step_id = detail["sections"][0]["steps"][0]["id"]
    assert client.get(f"{ME}/steps/{step_id}").status_code == 404


def test_an_administrator_previews_without_locks(client, world) -> None:
    detail = build_route(client, world)
    world.caller = world.admin

    me = client.get(f"{ME}/me").json()
    route = me["routes"][0]
    quiz_step = detail["sections"][1]["steps"][0]["id"]

    assert me["preview"] is True and route["locked"] is False
    assert [s["status"] for sec in route["sections"] for s in sec["steps"]] == [
        "available",
        "available",
    ]
    assert client.get(f"{ME}/steps/{quiz_step}").status_code == 200
    assert client.post(f"{ME}/steps/{quiz_step}/attendance").json()["status"] == "attended"


# --- Report ---


def test_the_report_has_every_audience_member_and_the_csv_every_attempt(client, world) -> None:
    detail = build_route(client, world)
    quiz_step = detail["sections"][1]["steps"][0]["id"]
    finish_general(client, world, world.executive)
    document_step = detail["sections"][0]["steps"][0]["id"]
    client.post(f"{ME}/steps/{document_step}/attendance")
    client.post(f"{ME}/steps/{quiz_step}/attendance")
    client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [0, 0]})
    client.post(f"{ME}/steps/{quiz_step}/attempts", json={"answers": [1, 0]})

    world.caller = world.reader
    assert client.get(f"{COMERCIAL}/routes/{detail['id']}/report").status_code == 403
    world.caller = world.manager
    report = client.get(f"{COMERCIAL}/routes/{detail['id']}/report").json()
    csv = client.get(f"{COMERCIAL}/routes/{detail['id']}/report", params={"format": "csv"})

    assert [s["section_title"] for s in report["steps"]] == [
        "Políticas comerciales",
        "Especialistas comerciales",
    ]
    people = {p["email"]: p for p in report["people"]}
    assert set(people) == {
        "jefe@jdh.com.co",
        "lector@jdh.com.co",
        "ejecutivo@jdh.com.co",
        "operador@jdh.com.co",
    }
    executive = people["ejecutivo@jdh.com.co"]
    assert executive["hire_date"] == "2026-11-02"
    assert (executive["area_name"], executive["role_name"]) == ("Comercial", "Ejecutivo comercial")
    assert (executive["completed_steps"], executive["total_steps"]) == (2, 2)
    quiz_cell = executive["cells"][1]
    assert (quiz_cell["best_score"], quiz_cell["passed"], quiz_cell["attempts"]) == (100, True, 2)
    operator = people["operador@jdh.com.co"]
    assert operator["area_name"] == "Call Center" and operator["total_steps"] == 1
    assert [c["assigned"] for c in operator["cells"]] == [True, False]

    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    lines = csv.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Nombre;Correo;Área;Rol;Asignación;Fecha de ingreso;Tramo;Paso")
    executive_rows = [line for line in lines if "ejecutivo@jdh.com.co" in line]
    # The document step without attempts, and the quiz step with its two attempts.
    assert len(executive_rows) == 3
    assert executive_rows[-1].endswith(";2;2;Sí")
    assert sum("operador@jdh.com.co" in line for line in lines) == 1


# --- Direct assignments ---


def assign(client, world, route_id: str, *people) -> object:
    world.caller = world.manager
    return client.post(
        f"{COMERCIAL}/routes/{route_id}/assignees",
        json={"user_ids": [str(p.user_id) for p in people]},
    )


def test_a_direct_assignment_gives_the_whole_route_to_another_area(client, world) -> None:
    detail = build_route(client, world)
    world.caller = world.ti_manager
    assert client.get(f"{ME}/me").json()["routes"] == []

    assigned = assign(client, world, detail["id"], world.ti_manager)
    world.caller = world.ti_manager
    route = client.get(f"{ME}/me").json()["routes"][0]

    assert assigned.status_code == 201
    assert [a["email"] for a in assigned.json()] == ["ti@jdh.com.co"]
    assert assigned.json()[0]["assigned_by"] == "jefe@jdh.com.co"
    assert route["assigned_directly"] is True and route["locked"] is True
    assert [s["title"] for s in route["sections"]] == [
        "Políticas comerciales",
        "Especialistas comerciales",
    ]
    finish_general(client, world, world.ti_manager)
    step_id = route["sections"][1]["steps"][0]["id"]
    document_step = route["sections"][0]["steps"][0]["id"]
    assert client.post(f"{ME}/steps/{document_step}/attendance").status_code == 200
    assert client.get(f"{ME}/steps/{step_id}").status_code == 200


def test_the_direct_assignment_joins_the_area_one_and_removing_it_keeps_records(
    client, world
) -> None:
    detail = build_route(client, world)
    finish_general(client, world, world.operator)
    document_step = detail["sections"][0]["steps"][0]["id"]
    client.post(f"{ME}/steps/{document_step}/attendance")
    assert client.get(f"{ME}/me").json()["routes"][0]["assigned_directly"] is False

    assign(client, world, detail["id"], world.operator)
    world.caller = world.operator
    both = client.get(f"{ME}/me").json()["routes"][0]
    world.caller = world.manager
    removed = client.delete(f"{COMERCIAL}/routes/{detail['id']}/assignees/{world.operator.user_id}")
    again = client.delete(f"{COMERCIAL}/routes/{detail['id']}/assignees/{world.operator.user_id}")
    world.caller = world.operator
    after = client.get(f"{ME}/me").json()["routes"][0]

    assert both["assigned_directly"] is True and both["total_steps"] == 2
    assert removed.status_code == 204 and again.status_code == 204
    # Back to the section for everyone, with the attendance kept.
    assert after["assigned_directly"] is False and after["total_steps"] == 1
    assert after["sections"][0]["steps"][0]["status"] == "completed"


def test_an_unpublished_route_is_not_shown_even_if_assigned(client, world) -> None:
    detail = build_route(client, world)
    assign(client, world, detail["id"], world.ti_manager)
    client.patch(f"{COMERCIAL}/routes/{detail['id']}", json={"published": False})

    world.caller = world.ti_manager
    assert client.get(f"{ME}/me").json()["routes"] == []


def test_assignments_need_manage_on_the_owner_area(client, world) -> None:
    detail = build_route(client, world)
    route_id = detail["id"]
    target = {"user_ids": [str(world.ti_manager.user_id)]}

    world.caller = world.reader
    assert client.get(f"{COMERCIAL}/routes/{route_id}/assignees").status_code == 403
    assert client.post(f"{COMERCIAL}/routes/{route_id}/assignees", json=target).status_code == 403
    assert client.get(f"{COMERCIAL}/people", params={"q": "ti"}).status_code == 403
    world.caller = world.executive
    assert client.get(f"{COMERCIAL}/people", params={"q": "ti"}).status_code == 403
    world.caller = world.ti_manager
    assert client.post(f"{COMERCIAL}/routes/{route_id}/assignees", json=target).status_code == 403
    assert client.get(f"{TI}/routes/{route_id}/assignees").status_code == 404

    first = assign(client, world, route_id, world.ti_manager, world.executive)
    repeat = assign(client, world, route_id, world.ti_manager)
    unknown = client.post(
        f"{COMERCIAL}/routes/{route_id}/assignees",
        json={"user_ids": [str(world.ti_manager.user_id), "00000000-0000-0000-0000-000000000001"]},
    )
    listing = client.get(f"{COMERCIAL}/routes/{route_id}/assignees").json()

    assert first.status_code == 201 and repeat.status_code == 201
    assert [a["email"] for a in repeat.json()] == ["ejecutivo@jdh.com.co", "ti@jdh.com.co"]
    assert unknown.status_code == 422
    assert len(listing) == 2
    assert client.get(f"{COMERCIAL}/routes").json()[0]["assignee_count"] == 2
    assert client.get(f"{COMERCIAL}/routes/{route_id}").json()["assignee_count"] == 2


def test_the_people_picker_finds_active_users(client, world) -> None:
    world.directory.sign_in("retirado@jdh.com.co", is_active=False)
    world.caller = world.manager

    found = client.get(f"{COMERCIAL}/people", params={"q": "ejecu"})
    retired = client.get(f"{COMERCIAL}/people", params={"q": "retirado"})
    blank = client.get(f"{COMERCIAL}/people", params={"q": "  "})

    assert found.status_code == 200
    assert found.json() == [
        {"id": str(world.executive.user_id), "display_name": None, "email": "ejecutivo@jdh.com.co"}
    ]
    assert retired.json() == [] and blank.json() == []


def test_the_report_adds_direct_assignees_with_every_step(client, world) -> None:
    detail = build_route(client, world)
    assign(client, world, detail["id"], world.ti_manager, world.operator)

    report = client.get(f"{COMERCIAL}/routes/{detail['id']}/report").json()
    csv = client.get(f"{COMERCIAL}/routes/{detail['id']}/report", params={"format": "csv"})

    people = {p["email"]: p for p in report["people"]}
    outsider = people["ti@jdh.com.co"]
    assert (outsider["area_name"], outsider["role_name"]) == ("", None)
    assert outsider["assigned_directly"] is True and outsider["total_steps"] == 2
    assert [c["assigned"] for c in outsider["cells"]] == [True, True]
    operator = people["operador@jdh.com.co"]
    assert operator["assigned_directly"] is True and operator["area_name"] == "Call Center"
    assert [c["assigned"] for c in operator["cells"]] == [True, True]
    assert people["ejecutivo@jdh.com.co"]["assigned_directly"] is False

    lines = csv.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Nombre;Correo;Área;Rol;Asignación;Fecha de ingreso")
    assignment = {line.split(";")[1]: line.split(";")[4] for line in lines[1:]}
    assert assignment["ti@jdh.com.co"] == "directa"
    assert assignment["operador@jdh.com.co"] == "área y directa"
    assert assignment["ejecutivo@jdh.com.co"] == "área"


# --- General manager (gestion-formacion) ---

ADMIN = "/api/v1/training/admin"


def gestor(world):
    """A TI member whose role holds manage on gestion-formacion (not rutas-formacion)."""

    person = world.directory.sign_in("formacion@jdh.com.co")
    role = world.run(world.areas.create_role("ti", "Gestor de formación", world.admin))
    world.run(
        world.areas.set_role_permissions(
            "ti", role.id, [("gestion-formacion", "manage")], world.admin
        )
    )
    world.run(world.areas.add_member("ti", "formacion@jdh.com.co", role.id, world.admin))
    return person


def test_the_general_manager_permission_is_its_own_key(client, world) -> None:
    manager = gestor(world)
    expected = {
        manager: (True, True),
        world.admin: (True, True),
        world.ti_manager: (False, False),
        world.manager: (False, False),
    }
    for person, (can_read, can_manage) in expected.items():
        world.caller = person
        assert client.get(f"{ADMIN}/permissions").json() == {
            "can_read": can_read,
            "can_manage": can_manage,
        }
    # Holding rutas-formacion in TI does not open every area's routes.
    world.caller = world.ti_manager
    assert client.get(f"{ADMIN}/routes").status_code == 403
    world.caller = manager
    assert client.get(f"{COMERCIAL}/routes").status_code == 403


def test_the_general_manager_manages_a_route_of_another_area(client, world) -> None:
    detail = build_route(client, world)
    manager = gestor(world)
    comercial_doc = world.documents.add(world.area_ids["comercial"], "Portafolio.pdf")
    ti_doc = world.documents.add(world.area_ids["ti"], "Ajeno.pdf")
    world.caller = manager

    listing = client.get(f"{ADMIN}/routes").json()
    missing_owner = client.post(f"{ADMIN}/routes", json={"title": "Sin dueña"})
    created = client.post(
        f"{ADMIN}/routes",
        json={"owner_area_slug": "comercial", "title": "Nuevos ingresos comerciales"},
    )
    section = client.post(
        f"{ADMIN}/routes/{created.json()['id']}/sections",
        json={"title": "Bienvenida", "for_everyone": True},
    ).json()["sections"][0]
    good = client.post(
        f"{ADMIN}/sections/{section['id']}/steps",
        json={"kind": "documento", "title": "Portafolio", "document_id": str(comercial_doc.id)},
    )
    foreign = client.post(
        f"{ADMIN}/sections/{section['id']}/steps",
        json={"kind": "documento", "title": "Ajeno", "document_id": str(ti_doc.id)},
    )
    patched = client.patch(f"{ADMIN}/routes/{detail['id']}", json={"title": "Comercial 2026"})
    assigned = client.post(
        f"{ADMIN}/routes/{detail['id']}/assignees",
        json={"user_ids": [str(world.ti_manager.user_id)]},
    )
    report = client.get(f"{ADMIN}/routes/{detail['id']}/report")
    people = client.get(f"{ADMIN}/people", params={"q": "ejecu"})

    # Every area route, never the general one, each with its owner area.
    assert [(r["title"], r["owner_area"]["slug"]) for r in listing] == [
        ("Comercial y Call Center", "comercial")
    ]
    assert missing_owner.status_code == 422
    assert created.status_code == 201
    assert created.json()["owner_area"] == {"slug": "comercial", "name": "Comercial"}
    assert [a["slug"] for a in created.json()["audience"]] == ["comercial"]
    assert good.status_code == 201 and foreign.status_code == 422
    assert patched.json()["title"] == "Comercial 2026"
    assert assigned.status_code == 201
    assert report.status_code == 200 and len(report.json()["people"]) == 5
    assert people.json()[0]["email"] == "ejecutivo@jdh.com.co"
    # The area's own listing carries the owner too.
    world.caller = world.manager
    assert client.get(f"{COMERCIAL}/routes").json()[0]["owner_area"]["slug"] == "comercial"


def test_a_general_reader_reads_but_does_not_write(client, world) -> None:
    detail = build_route(client, world)
    reader = world.directory.sign_in("auditor@jdh.com.co")
    role = world.run(world.areas.create_role("ti", "Auditor", world.admin))
    world.run(
        world.areas.set_role_permissions(
            "ti", role.id, [("gestion-formacion", "read")], world.admin
        )
    )
    world.run(world.areas.add_member("ti", "auditor@jdh.com.co", role.id, world.admin))
    world.caller = reader

    assert client.get(f"{ADMIN}/routes/{detail['id']}").status_code == 200
    assert client.patch(f"{ADMIN}/routes/{detail['id']}", json={"title": "X"}).status_code == 403
    assert client.get(f"{ADMIN}/routes/{detail['id']}/report").status_code == 403


def test_the_document_picker_searches_only_the_owner_area(client, world) -> None:
    detail = build_route(client, world)
    world.documents.add(world.area_ids["comercial"], "Lista de precios.xlsx")
    world.documents.add(world.area_ids["ti"], "Política TI.pdf")
    manager = gestor(world)

    world.caller = world.manager
    by_area = client.get(f"{COMERCIAL}/routes/{detail['id']}/documents")
    filtered = client.get(f"{COMERCIAL}/routes/{detail['id']}/documents", params={"q": "lista"})
    world.caller = manager
    by_admin = client.get(f"{ADMIN}/routes/{detail['id']}/documents")
    world.caller = world.reader
    refused = client.get(f"{COMERCIAL}/routes/{detail['id']}/documents")

    names = sorted(d["name"] for d in by_area.json()["items"])
    assert by_area.status_code == 200
    assert names == ["Lista de precios", "Política comercial"]
    assert {d["area_id"] for d in by_area.json()["items"]} == {str(world.area_ids["comercial"])}
    assert [d["name"] for d in filtered.json()["items"]] == ["Lista de precios"]
    assert sorted(d["name"] for d in by_admin.json()["items"]) == names
    assert set(by_area.json()) == {"items", "total", "page", "size", "pages"}
    assert refused.status_code == 403
