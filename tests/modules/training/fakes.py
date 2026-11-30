"""In-memory doubles of the training ports."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.core.errors import ConflictError, NotFoundError
from app.modules.documents.domain.entities import Document
from app.modules.training.domain.entities import (
    SIG,
    Attempt,
    Question,
    Route,
    Section,
    Step,
)
from app.modules.training.domain.ports import (
    Assignment,
    DocumentRef,
    DocumentSearchPage,
    DownloadLink,
    Person,
)

START = datetime(2026, 11, 30, 8, tzinfo=UTC)


class Clock:
    """A clock that moves one minute on every read, so records keep their order."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def general_route() -> Route:
    """The general route as the migration seeds it."""

    route_id, section_id = uuid.uuid4(), uuid.uuid4()
    steps = [
        Step(uuid.uuid4(), section_id, n, SIG, title, sig_modulo=module)
        for n, (module, title) in enumerate(
            (
                ("cultura", "Cultura, valores y propósito"),
                ("gestion", "Sistema Integrado de Gestión"),
                ("sst-cumplimiento", "SST y cumplimiento normativo"),
            ),
            start=1,
        )
    ]
    section = Section(section_id, route_id, "Sistema Integrado de Gestión", 1, True, [], steps)
    return Route(
        route_id,
        "induccion-general",
        "Inducción general",
        None,
        None,
        True,
        True,
        START,
        START,
        [],
        [section],
    )


class FakeTrainingRepository:
    def __init__(self) -> None:
        self.clock = Clock()
        self.routes: dict[uuid.UUID, Route] = {}
        self.attendance: dict[tuple[uuid.UUID, uuid.UUID], datetime] = {}
        self.attempts: list[Attempt] = []
        # (route, user) -> assignment, in insertion order.
        self.assigned: dict[tuple[uuid.UUID, uuid.UUID], Assignment] = {}
        general = general_route()
        self.routes[general.id] = general

    # --- Direct assignments ---

    async def routes_assigned_to(self, user_id):
        return {r for r, u in self.assigned if u == user_id}

    async def assignments(self, route_id):
        return [a for (r, _), a in self.assigned.items() if r == route_id]

    async def assignment_counts(self, route_ids):
        wanted = set(route_ids)
        counts: dict[uuid.UUID, int] = {}
        for r, _ in self.assigned:
            if r in wanted:
                counts[r] = counts.get(r, 0) + 1
        return counts

    async def assign(self, route_id, user_ids, assigned_by):
        for user_id in user_ids:
            self.assigned.setdefault(
                (route_id, user_id), Assignment(route_id, user_id, assigned_by, self.clock())
            )

    async def unassign(self, route_id, user_id):
        self.assigned.pop((route_id, user_id), None)

    # --- Helpers ---

    def _copy(self, route: Route) -> Route:
        return replace(
            route,
            audience_area_ids=list(route.audience_area_ids),
            sections=[
                replace(
                    s,
                    role_ids=list(s.role_ids),
                    steps=[replace(st, questions=list(st.questions)) for st in s.steps],
                )
                for s in route.sections
            ],
        )

    def _section(self, section_id):
        for route in self.routes.values():
            for section in route.sections:
                if section.id == section_id:
                    return route, section
        raise NotFoundError("section")

    def _step(self, step_id):
        for route in self.routes.values():
            for section in route.sections:
                for step in section.steps:
                    if step.id == step_id:
                        return route, section, step
        raise NotFoundError("step")

    def _touch(self, route: Route) -> None:
        route.updated_at = self.clock()

    def _attended(self, step_ids) -> bool:
        ids = set(step_ids)
        return any(step_id in ids for _, step_id in self.attendance)

    # --- Loading ---

    async def general_route(self):
        found = [r for r in self.routes.values() if r.is_general]
        return self._copy(found[0]) if found else None

    async def published_area_routes(self):
        routes = [r for r in self.routes.values() if r.published and not r.is_general]
        return [self._copy(r) for r in sorted(routes, key=lambda r: r.title.lower())]

    async def routes_of_area(self, owner_area_id):
        routes = [r for r in self.routes.values() if r.owner_area_id == owner_area_id]
        return [self._copy(r) for r in sorted(routes, key=lambda r: r.title.lower())]

    async def area_routes(self):
        routes = [r for r in self.routes.values() if not r.is_general]
        return [self._copy(r) for r in sorted(routes, key=lambda r: r.title.lower())]

    async def get_route(self, route_id):
        route = self.routes.get(route_id)
        return self._copy(route) if route else None

    async def route_of_section(self, section_id):
        try:
            return self._section(section_id)[0].id
        except NotFoundError:
            return None

    async def route_of_step(self, step_id):
        try:
            return self._step(step_id)[0].id
        except NotFoundError:
            return None

    async def slug_taken(self, slug):
        return any(r.slug == slug for r in self.routes.values())

    # --- Writing ---

    async def create_route(
        self, slug, title, description, owner_area_id, audience_area_ids, created_by
    ):
        now = self.clock()
        route = Route(
            uuid.uuid4(),
            slug,
            title,
            description,
            owner_area_id,
            False,
            False,
            now,
            now,
            list(dict.fromkeys(audience_area_ids)),
            [],
        )
        self.routes[route.id] = route
        return route.id

    async def update_route(
        self, route_id, title, description, published, audience_area_ids, section_roles
    ):
        route = self.routes[route_id]
        route.title, route.description, route.published = title, description, published
        route.audience_area_ids = list(dict.fromkeys(audience_area_ids))
        for section in route.sections:
            if section.id in section_roles:
                section.role_ids = list(section_roles[section.id])
        self._touch(route)

    async def delete_route(self, route_id):
        route = self.routes[route_id]
        if self._attended(s.id for _, s in route.steps()):
            raise ConflictError("attended")
        del self.routes[route_id]

    async def add_section(self, route_id, title, for_everyone, role_ids):
        route = self.routes[route_id]
        section = Section(
            uuid.uuid4(), route_id, title, len(route.sections) + 1, for_everyone, list(role_ids)
        )
        route.sections.append(section)
        self._touch(route)
        return section.id

    async def update_section(self, section_id, title, for_everyone, role_ids):
        route, section = self._section(section_id)
        section.title, section.for_everyone, section.role_ids = title, for_everyone, list(role_ids)
        self._touch(route)

    async def delete_section(self, section_id):
        route, section = self._section(section_id)
        if self._attended(s.id for s in section.steps):
            raise ConflictError("attended")
        route.sections.remove(section)
        for n, s in enumerate(route.sections, start=1):
            s.position = n
        self._touch(route)

    async def order_sections(self, route_id, section_ids):
        route = self.routes[route_id]
        by_id = {s.id: s for s in route.sections}
        route.sections = [by_id[i] for i in section_ids]
        for n, s in enumerate(route.sections, start=1):
            s.position = n
        self._touch(route)

    async def add_step(self, section_id, fields):
        route, section = self._section(section_id)
        step = Step(
            uuid.uuid4(),
            section_id,
            len(section.steps) + 1,
            fields.kind,
            fields.title,
            fields.description,
            fields.document_id,
            fields.url,
        )
        section.steps.append(step)
        self._touch(route)
        return step.id

    async def update_step(self, step_id, fields):
        route, _, step = self._step(step_id)
        step.kind, step.title, step.description = fields.kind, fields.title, fields.description
        step.document_id, step.url = fields.document_id, fields.url
        self._touch(route)

    async def delete_step(self, step_id):
        route, section, step = self._step(step_id)
        if self._attended([step_id]):
            raise ConflictError("attended")
        section.steps.remove(step)
        for n, s in enumerate(section.steps, start=1):
            s.position = n
        self._touch(route)

    async def order_steps(self, section_id, step_ids):
        route, section = self._section(section_id)
        by_id = {s.id: s for s in section.steps}
        section.steps = [by_id[i] for i in step_ids]
        for n, s in enumerate(section.steps, start=1):
            s.position = n
        self._touch(route)

    async def replace_quiz(self, step_id, passing_score, questions):
        route, _, step = self._step(step_id)
        step.passing_score = passing_score
        step.questions = [
            Question(uuid.uuid4(), q.text, list(q.options), q.correct_index) for q in questions
        ]
        self._touch(route)

    # --- Attendance and attempts ---

    async def attendance_counts(self, step_ids):
        counts: dict[uuid.UUID, int] = {}
        wanted = set(step_ids)
        for _, step_id in self.attendance:
            if step_id in wanted:
                counts[step_id] = counts.get(step_id, 0) + 1
        return counts

    async def attendance_of(self, user_id, step_ids):
        wanted = set(step_ids)
        return {s: at for (u, s), at in self.attendance.items() if u == user_id and s in wanted}

    async def attempts_of(self, user_id, step_ids):
        wanted = set(step_ids)
        found = [a for a in self.attempts if a.user_id == user_id and a.step_id in wanted]
        return sorted(found, key=lambda a: a.created_at, reverse=True)

    async def confirm_attendance(self, user_id, step_id):
        return self.attendance.setdefault((user_id, step_id), self.clock())

    async def add_attempt(self, user_id, step_id, answers, score, passed, correct_count, total):
        attempt = Attempt(
            uuid.uuid4(),
            user_id,
            step_id,
            list(answers),
            score,
            passed,
            correct_count,
            total,
            self.clock(),
        )
        self.attempts.append(attempt)
        return attempt

    async def step_attendance(self, step_ids):
        wanted = set(step_ids)
        return [(u, s, at) for (u, s), at in self.attendance.items() if s in wanted]

    async def step_attempts(self, step_ids):
        wanted = set(step_ids)
        return sorted((a for a in self.attempts if a.step_id in wanted), key=lambda a: a.created_at)


class FakeDocuments:
    """Documents of the Documentos module, keyed by id; ``slugs`` maps area slug -> id."""

    def __init__(self) -> None:
        self.documents: dict[uuid.UUID, DocumentRef] = {}
        self.slugs: dict[str, uuid.UUID] = {}

    async def search(self, area_slug, text, page, size, principal):
        area_id = self.slugs[area_slug]
        items = [
            Document(
                id=d.id,
                area_id=d.area_id,
                folder_id=uuid.uuid4(),
                name=d.name,
                original_filename=d.name,
                extension=d.extension,
                content_type="application/pdf",
                size_bytes=d.size_bytes,
                checksum_sha256="0" * 64,
                storage_key=f"k/{d.id}",
                description=None,
                tags=[],
                uploaded_by="t",
                created_at=START,
                updated_at=START,
            )
            for d in self.documents.values()
            if d.area_id == area_id and (not text or text.lower() in d.name.lower())
        ]
        return DocumentSearchPage(items, len(items), page, size, 1 if items else 0)

    def add(self, area_id, name="Política.pdf") -> DocumentRef:
        stem, _, extension = name.rpartition(".")
        document = DocumentRef(uuid.uuid4(), area_id, stem, extension, 1234)
        self.documents[document.id] = document
        return document

    async def get(self, document_id, principal):
        return self.documents.get(document_id)

    async def download_link(self, document_id, principal):
        document = self.documents[document_id]
        filename = f"{document.name}.{document.extension}"
        return DownloadLink(f"https://s3.test/{document_id}", filename, 300)


class FakePeople:
    """Users of the shared fake directory, and hire dates by user."""

    def __init__(self, directory) -> None:
        self.directory = directory
        self.hired: dict[uuid.UUID, object] = {}

    async def get_users(self, user_ids):
        found = await self.directory.get_users(list(user_ids))
        return {i: Person(u.id, u.email, u.display_name, u.is_active) for i, u in found.items()}

    async def hire_dates(self, user_ids):
        return {i: self.hired[i] for i in user_ids if i in self.hired}

    async def search(self, query, limit):
        return [
            Person(u.id, u.email, u.display_name, u.is_active)
            for u in await self.directory.search_users(query, limit)
        ]
