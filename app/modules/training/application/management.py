"""How the owner area builds and follows up its training routes.

Rules:
- ``read`` on ``rutas-formacion`` in the owner area reads its routes; ``manage`` writes them
  and opens the report. The area's leader and its responsible manage, as in every module.
- A route of another area, and the general route, answer 404.
- The owner area is always in the audience. ``role_ids`` must belong to audience areas, and
  taking an area out of the audience drops its roles from every section.
- A step is a document of the owner area or an http(s) link. Its quiz is replaced whole and
  earlier attempts are kept.
- Something with attendance is not deleted (409): unpublish the route instead.
- ``manage`` also assigns a route to particular people, whatever their area: they see every
  section. Removing the assignment keeps their attendance and attempts.
- The general manager (``gestion-formacion`` in any area where it is on, TI by default) does all
  of this on every area's routes: every use case takes ``slug=None`` for that scope.
- The report has one row per active member of the audience areas, including people with no
  step assigned yet, and per person the route is assigned to directly.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.training.application.dto import (
    AreaOption,
    AssigneeView,
    QuizCommand,
    ReportCell,
    ReportPerson,
    ReportStep,
    RoleView,
    RouteAdminView,
    RouteCommand,
    RouteReport,
    SectionCommand,
    StepCommand,
)
from app.modules.training.domain.entities import (
    DOCUMENTO,
    EDITABLE_KINDS,
    ENLACE,
    Attempt,
    Membership,
    Route,
    check_order,
    clean_description,
    clean_quiz,
    clean_title,
    clean_url,
    slugify,
    visible_steps,
)
from app.modules.training.domain.ports import (
    AreaAccess,
    AreaDirectory,
    AreaInfo,
    DocumentSearchPage,
    People,
    Person,
    StepFields,
    TrainingDocuments,
    TrainingRepository,
)

# Module key in the permission catalog, and its two actions.
MODULE = "rutas-formacion"
READ = "read"
MANAGE = "manage"

# The general manager (2026-11-30): every area's routes, on by default only in TI.
ADMIN_MODULE = "gestion-formacion"

PEOPLE_LIMIT = 20

_NO_ROUTE = "Ruta de formación no encontrada en esta área"
_NO_SECTION = "Tramo no encontrado en esta área"
_NO_STEP = "Paso no encontrado en esta área"


class _AreaLike(Protocol):
    id: UUID
    slug: str
    name: str


class TrainingManagementService:
    """Coordinate the routes an area owns."""

    def __init__(
        self,
        repository: TrainingRepository,
        access: AreaAccess,
        areas: AreaDirectory,
        documents: TrainingDocuments,
        people: People,
    ) -> None:
        """Create the service with its ports.

        Args:
            repository (TrainingRepository): Routes, attendance and attempts.
            access (AreaAccess): Module permissions of the areas module.
            areas (AreaDirectory): Areas, roles and memberships.
            documents (TrainingDocuments): Documents of the Documentos module.
            people (People): Users and their hire date.
        """

        self.repository = repository
        self.access = access
        self.areas = areas
        self.documents = documents
        self.people = people

    # --- Helpers ---

    async def _area(self, slug: str | None, principal: Principal, action: str) -> AreaInfo | None:
        """The scope of the call: the owner area, or ``None`` for the general manager.

        A slug asks for ``action`` on ``rutas-formacion`` in that area. ``None`` asks for it on
        ``gestion-formacion`` in any area where that module is on, and covers every area.
        """

        if slug is None:
            if not await self.access.allows(principal, None, ADMIN_MODULE, action):
                verb = "gestionar" if action == MANAGE else "consultar"
                raise ForbiddenError(f"No tienes permiso para {verb} {ADMIN_MODULE}")
            return None
        area: _AreaLike = await self.access.authorize(slug, principal, MODULE, action)
        return AreaInfo(area.id, area.slug, area.name)

    async def _route(
        self, area: AreaInfo | None, route_id: UUID | None, missing: str = _NO_ROUTE
    ) -> Route:
        route = await self.repository.get_route(route_id) if route_id else None
        if route is None or route.is_general:
            raise NotFoundError(missing)
        if area is not None and route.owner_area_id != area.id:
            raise NotFoundError(missing)
        return route

    async def _route_of_section(self, area: AreaInfo | None, section_id: UUID) -> Route:
        return await self._route(
            area, await self.repository.route_of_section(section_id), _NO_SECTION
        )

    async def _route_of_step(self, area: AreaInfo | None, step_id: UUID) -> Route:
        return await self._route(area, await self.repository.route_of_step(step_id), _NO_STEP)

    async def _view(
        self,
        route: Route,
        principal: Principal,
        *,
        detail: bool,
        assignee_count: int | None = None,
    ) -> RouteAdminView:
        if assignee_count is None:
            counts = await self.repository.assignment_counts([route.id])
            assignee_count = counts.get(route.id, 0)
        areas = {a.id: a for a in await self.areas.areas()}
        audience = sorted(
            (areas[i] for i in route.audience_area_ids if i in areas), key=lambda a: a.name
        )
        roles: dict[UUID, RoleView] = {}
        documents = {}
        attendance: dict[UUID, int] = {}
        if detail:
            wanted = {r for s in route.sections for r in s.role_ids}
            roles = {
                role.id: RoleView(role, areas[role.area_id])
                for role in await self.areas.roles()
                if role.id in wanted and role.area_id in areas
            }
            for _, step in route.steps():
                if step.document_id and step.document_id not in documents:
                    found = await self.documents.get(step.document_id, principal)
                    if found:
                        documents[found.id] = found
            attendance = await self.repository.attendance_counts(s.id for _, s in route.steps())
        return RouteAdminView(
            route,
            audience,
            roles,
            documents,
            attendance,
            assignee_count,
            areas.get(route.owner_area_id) if route.owner_area_id else None,
        )

    async def _detail(self, route_id: UUID, principal: Principal) -> RouteAdminView:
        route = await self.repository.get_route(route_id)
        if route is None:
            raise NotFoundError(_NO_ROUTE)
        return await self._view(route, principal, detail=True)

    async def _audience(self, owner_id: UUID, slugs: list[str]) -> list[UUID]:
        by_slug = {a.slug: a for a in await self.areas.areas()}
        unknown = sorted({s for s in slugs if s not in by_slug})
        if unknown:
            raise InvalidInputError(f"Áreas desconocidas: {', '.join(unknown)}")
        return list(dict.fromkeys([owner_id, *(by_slug[s].id for s in slugs)]))

    async def _check_roles(self, role_ids: list[UUID], audience: list[UUID]) -> list[UUID]:
        if not role_ids:
            return []
        roles = {r.id: r for r in await self.areas.roles()}
        allowed = set(audience)
        wrong = [r for r in role_ids if r not in roles or roles[r].area_id not in allowed]
        if wrong:
            raise InvalidInputError("Cada rol debe ser de un área de la audiencia de la ruta")
        return list(dict.fromkeys(role_ids))

    async def _refuse_attended(self, step_ids: list[UUID], message: str) -> None:
        if any((await self.repository.attendance_counts(step_ids)).values()):
            raise ConflictError(message)

    async def _step_fields(
        self, owner_area_id: UUID, command: StepCommand, principal: Principal, current=None
    ) -> StepFields:
        def pick(name: str):
            if name in command.fields or current is None:
                return getattr(command, name)
            return getattr(current, name)

        kind = pick("kind")
        if kind not in EDITABLE_KINDS:
            raise InvalidInputError("El tipo de paso debe ser documento o enlace")
        title = clean_title(pick("title") or "")
        description = clean_description(pick("description"))
        if kind == DOCUMENTO:
            document_id = pick("document_id")
            if document_id is None:
                raise InvalidInputError("Elige un documento del repositorio del área")
            document = await self.documents.get(document_id, principal)
            if document is None or document.area_id != owner_area_id:
                raise InvalidInputError("El documento debe ser del repositorio del área dueña")
            return StepFields(DOCUMENTO, title, description, document_id, None)
        return StepFields(ENLACE, title, description, None, clean_url(pick("url")))

    async def _unique_slug(self, title: str) -> str:
        base = slugify(title)
        candidate, n = base, 1
        while await self.repository.slug_taken(candidate):
            n += 1
            candidate = f"{base[: 100 - len(str(n)) - 1]}-{n}"
        return candidate

    # --- Permissions and options ---

    async def permissions(self, slug: str | None, principal: Principal) -> tuple[bool, bool]:
        """What the caller may do with the module in the area, or as the general manager.

        Args:
            slug (str | None): Area slug; ``None`` asks for ``gestion-formacion``.
            principal (Principal): The caller.

        Returns:
            tuple[bool, bool]: ``can_read`` and ``can_manage``; never raises for lack of
                permission.
        """

        module = MODULE if slug is not None else ADMIN_MODULE
        return (
            await self.access.allows(principal, slug, module, READ),
            await self.access.allows(principal, slug, module, MANAGE),
        )

    async def options(self, slug: str | None, principal: Principal) -> list[AreaOption]:
        """Every area with its roles, for the audience and section pickers.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            principal (Principal): The caller.

        Returns:
            list[AreaOption]: Areas in display order, roles by name.
        """

        await self._area(slug, principal, READ)
        roles: dict[UUID, list] = defaultdict(list)
        for role in await self.areas.roles():
            roles[role.area_id].append(role)
        return [
            AreaOption(area, sorted(roles.get(area.id, []), key=lambda r: r.name.lower()))
            for area in await self.areas.areas()
        ]

    # --- Routes ---

    async def list_routes(self, slug: str | None, principal: Principal) -> list[RouteAdminView]:
        """The routes the area owns.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            principal (Principal): The caller.

        Returns:
            list[RouteAdminView]: Routes ordered by title, without the general route.
        """

        area = await self._area(slug, principal, READ)
        found = (
            await self.repository.area_routes()
            if area is None
            else await self.repository.routes_of_area(area.id)
        )
        routes = [r for r in found if not r.is_general]
        counts = await self.repository.assignment_counts(r.id for r in routes)
        return [
            await self._view(route, principal, detail=False, assignee_count=counts.get(route.id, 0))
            for route in routes
        ]

    # --- Direct assignments ---

    async def _assignees(self, route_id: UUID) -> list[AssigneeView]:
        assignments = await self.repository.assignments(route_id)
        users = await self.people.get_users(a.user_id for a in assignments)
        views = [
            AssigneeView(
                user_id=a.user_id,
                name=(users[a.user_id].display_name or users[a.user_id].email or str(a.user_id))
                if a.user_id in users
                else str(a.user_id),
                email=users[a.user_id].email if a.user_id in users else None,
                assigned_by=a.assigned_by,
                assigned_at=a.assigned_at,
            )
            for a in assignments
        ]
        return sorted(views, key=lambda v: v.name.casefold())

    async def assignees(
        self, slug: str | None, route_id: UUID, principal: Principal
    ) -> list[AssigneeView]:
        """The people a route is assigned to directly.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            list[AssigneeView]: By name.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        return await self._assignees(route.id)

    async def assign(
        self, slug: str | None, route_id: UUID, user_ids: list[UUID], principal: Principal
    ) -> list[AssigneeView]:
        """Assign a route to particular people, whatever their area: they see every section.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            user_ids (list[UUID]): Active platform users; someone already assigned is fine.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            list[AssigneeView]: Every person the route is assigned to, by name.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        wanted = list(dict.fromkeys(user_ids))
        users = await self.people.get_users(wanted)
        unknown = [u for u in wanted if u not in users or not users[u].is_active]
        if unknown:
            raise InvalidInputError("Cada persona debe ser un usuario activo de la plataforma")
        await self.repository.assign(route.id, wanted, principal.email)
        return await self._assignees(route.id)

    async def unassign(
        self, slug: str | None, route_id: UUID, user_id: UUID, principal: Principal
    ) -> None:
        """Remove a direct assignment; the person's attendance and attempts stay.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            user_id (UUID): The person; succeeds when the route was not assigned to them.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            None
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        await self.repository.unassign(route.id, user_id)

    async def search_people(
        self, slug: str | None, query: str | None, principal: Principal
    ) -> list[Person]:
        """Active platform users by name or email, for the assignment picker.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            query (str | None): Text to look for; blank finds nobody.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            list[Person]: At most 20 users, by name.
        """

        await self._area(slug, principal, MANAGE)
        text = (query or "").strip()
        if not text:
            return []
        return await self.people.search(text, PEOPLE_LIMIT)

    async def route_documents(
        self,
        slug: str | None,
        route_id: UUID,
        query: str | None,
        page: int,
        size: int,
        principal: Principal,
    ) -> DocumentSearchPage:
        """Documents of the route's owner area, for a step's document picker.

        The caller does not need ``documentos`` in that area: TI's general manager picks a
        document of Comercial without access to Comercial's document manager.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            query (str | None): Text in the name, file name or description.
            page (int): 1-based page.
            size (int): Page size, up to 100.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            DocumentSearchPage: The same page as ``/documents/search``, newest first.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        owner = next((a for a in await self.areas.areas() if a.id == route.owner_area_id), None)
        if owner is None:
            raise NotFoundError(_NO_ROUTE)
        return await self.documents.search(owner.slug, query, page, size, principal)

    async def get_route(
        self, slug: str | None, route_id: UUID, principal: Principal
    ) -> RouteAdminView:
        """One route of the area with its sections, steps and quizzes.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, READ)
        return await self._view(await self._route(area, route_id), principal, detail=True)

    async def create_route(
        self, slug: str | None, command: RouteCommand, principal: Principal
    ) -> RouteAdminView:
        """Create an unpublished route; the owner area joins the audience.

        Args:
            slug (str | None): Area slug (the owner); ``None`` for the general manager, who
                names the owner in ``command.owner_area_slug``.
            command (RouteCommand): Title, description and audience.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The new route.
        """

        area = await self._area(slug, principal, MANAGE)
        if area is None:
            owner_slug = (command.owner_area_slug or "").strip()
            area = await self.areas.area_by_slug(owner_slug) if owner_slug else None
            if area is None:
                raise InvalidInputError("Elige un área dueña que exista")
        title = clean_title(command.title or "")
        audience = await self._audience(area.id, command.audience_area_slugs or [])
        route_id = await self.repository.create_route(
            await self._unique_slug(title),
            title,
            clean_description(command.description),
            area.id,
            audience,
            principal.email,
        )
        return await self._detail(route_id, principal)

    async def update_route(
        self, slug: str | None, route_id: UUID, command: RouteCommand, principal: Principal
    ) -> RouteAdminView:
        """Change the title, description, audience or publication of a route.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            command (RouteCommand): The fields to change.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        title = route.title
        if "title" in command.fields and command.title is not None:
            title = clean_title(command.title)
        description = route.description
        if "description" in command.fields:
            description = clean_description(command.description)
        published = route.published
        if "published" in command.fields and command.published is not None:
            published = command.published
        audience = route.audience_area_ids
        section_roles: dict[UUID, list[UUID]] = {}
        if "audience_area_slugs" in command.fields and command.audience_area_slugs is not None:
            audience = await self._audience(route.owner_area_id, command.audience_area_slugs)
            kept = set(audience)
            roles = {r.id: r.area_id for r in await self.areas.roles()}
            for section in route.sections:
                remaining = [r for r in section.role_ids if roles.get(r) in kept]
                if remaining != section.role_ids:
                    section_roles[section.id] = remaining
        await self.repository.update_route(
            route.id, title, description, published, audience, section_roles
        )
        return await self._detail(route.id, principal)

    async def delete_route(self, slug: str | None, route_id: UUID, principal: Principal) -> None:
        """Delete a route nobody has attended.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            principal (Principal): The caller.

        Returns:
            None
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        await self._refuse_attended(
            [s.id for _, s in route.steps()],
            "Alguien ya confirmó asistencia: despublica la ruta en lugar de borrarla",
        )
        await self.repository.delete_route(route.id)

    # --- Sections ---

    async def add_section(
        self, slug: str | None, route_id: UUID, command: SectionCommand, principal: Principal
    ) -> RouteAdminView:
        """Append a section to a route.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            command (SectionCommand): Title, ``for_everyone`` and roles.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        role_ids = await self._check_roles(command.role_ids or [], route.audience_area_ids)
        await self.repository.add_section(
            route.id, clean_title(command.title or ""), bool(command.for_everyone), role_ids
        )
        return await self._detail(route.id, principal)

    async def update_section(
        self, slug: str | None, section_id: UUID, command: SectionCommand, principal: Principal
    ) -> RouteAdminView:
        """Change a section's title, ``for_everyone`` or roles.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            section_id (UUID): The section.
            command (SectionCommand): The fields to change.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_section(area, section_id)
        section = route.section(section_id)
        title = section.title
        if "title" in command.fields and command.title is not None:
            title = clean_title(command.title)
        for_everyone = section.for_everyone
        if "for_everyone" in command.fields and command.for_everyone is not None:
            for_everyone = command.for_everyone
        role_ids = section.role_ids
        if "role_ids" in command.fields and command.role_ids is not None:
            role_ids = await self._check_roles(command.role_ids, route.audience_area_ids)
        await self.repository.update_section(section.id, title, for_everyone, role_ids)
        return await self._detail(route.id, principal)

    async def delete_section(
        self, slug: str | None, section_id: UUID, principal: Principal
    ) -> RouteAdminView:
        """Delete a section whose steps nobody has attended.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            section_id (UUID): The section.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_section(area, section_id)
        section = route.section(section_id)
        await self._refuse_attended(
            [s.id for s in section.steps], "Alguien ya confirmó asistencia a un paso de este tramo"
        )
        await self.repository.delete_section(section.id)
        return await self._detail(route.id, principal)

    async def order_sections(
        self, slug: str | None, route_id: UUID, ids: list[UUID], principal: Principal
    ) -> RouteAdminView:
        """Reorder the sections of a route.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            ids (list[UUID]): Every section of the route, in the new order.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        order = check_order((s.id for s in route.sections), ids, "tramo")
        await self.repository.order_sections(route.id, order)
        return await self._detail(route.id, principal)

    # --- Steps ---

    async def add_step(
        self, slug: str | None, section_id: UUID, command: StepCommand, principal: Principal
    ) -> RouteAdminView:
        """Append a step (a document of the area or a link) to a section.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            section_id (UUID): The section.
            command (StepCommand): Kind, title, description, document or link.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_section(area, section_id)
        fields = await self._step_fields(route.owner_area_id, command, principal)
        await self.repository.add_step(section_id, fields)
        return await self._detail(route.id, principal)

    async def update_step(
        self, slug: str | None, step_id: UUID, command: StepCommand, principal: Principal
    ) -> RouteAdminView:
        """Change a step's fields; the result must still be a valid document or link.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            step_id (UUID): The step.
            command (StepCommand): The fields to change.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_step(area, step_id)
        _, step = route.step(step_id)
        fields = await self._step_fields(route.owner_area_id, command, principal, current=step)
        await self.repository.update_step(step.id, fields)
        return await self._detail(route.id, principal)

    async def delete_step(
        self, slug: str | None, step_id: UUID, principal: Principal
    ) -> RouteAdminView:
        """Delete a step nobody has attended.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            step_id (UUID): The step.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_step(area, step_id)
        await self._refuse_attended([step_id], "Alguien ya confirmó asistencia a este paso")
        await self.repository.delete_step(step_id)
        return await self._detail(route.id, principal)

    async def order_steps(
        self, slug: str | None, section_id: UUID, ids: list[UUID], principal: Principal
    ) -> RouteAdminView:
        """Reorder the steps of a section.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            section_id (UUID): The section.
            ids (list[UUID]): Every step of the section, in the new order.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_section(area, section_id)
        section = route.section(section_id)
        order = check_order((s.id for s in section.steps), ids, "paso")
        await self.repository.order_steps(section.id, order)
        return await self._detail(route.id, principal)

    async def replace_quiz(
        self, slug: str | None, step_id: UUID, command: QuizCommand, principal: Principal
    ) -> RouteAdminView:
        """Replace the whole quiz of a step; ``None`` with no questions removes it.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            step_id (UUID): The step.
            command (QuizCommand): Passing score and questions.
            principal (Principal): The caller.

        Returns:
            RouteAdminView: The route. Earlier attempts are kept.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route_of_step(area, step_id)
        passing_score, questions = clean_quiz(command.passing_score, command.questions)
        await self.repository.replace_quiz(step_id, passing_score, questions)
        return await self._detail(route.id, principal)

    # --- Report ---

    async def report(self, slug: str | None, route_id: UUID, principal: Principal) -> RouteReport:
        """Attendance and evaluation of each member of the audience on each step.

        Args:
            slug (str | None): Area slug; ``None`` for the general manager.
            route_id (UUID): The route.
            principal (Principal): The caller; needs ``manage``.

        Returns:
            RouteReport: The steps of the route in order and one row per active member of the
                audience areas or person it is assigned to directly, by name. A person in two
                audience areas has one row; a direct assignment has every step assigned.
        """

        area = await self._area(slug, principal, MANAGE)
        route = await self._route(area, route_id)
        steps = route.steps()
        step_ids = [s.id for _, s in steps]
        areas = {a.id: a for a in await self.areas.areas()}
        roles = {r.id: r for r in await self.areas.roles()}

        memberships: dict[UUID, list[Membership]] = defaultdict(list)
        for member in await self.areas.members(route.audience_area_ids):
            memberships[member.user_id].append(Membership(member.area_id, member.role_id))
        direct = {a.user_id for a in await self.repository.assignments(route.id)}
        users = {
            user_id: user
            for user_id, user in (
                await self.people.get_users(dict.fromkeys([*memberships, *direct]))
            ).items()
            if user.is_active
        }
        hire_dates = await self.people.hire_dates(list(users))
        attendance: dict[tuple[UUID, UUID], datetime] = {
            (user_id, step_id): at
            for user_id, step_id, at in await self.repository.step_attendance(step_ids)
        }
        attempts: dict[tuple[UUID, UUID], list[Attempt]] = defaultdict(list)
        for attempt in await self.repository.step_attempts(step_ids):
            attempts[(attempt.user_id, attempt.step_id)].append(attempt)

        people: list[ReportPerson] = []
        for user_id, user in users.items():
            mine = sorted(
                memberships.get(user_id, []),
                key=lambda m: areas[m.area_id].name if m.area_id in areas else "",
            )
            assigned_directly = user_id in direct
            assigned = {s.id for _, s in visible_steps(route, mine, direct=assigned_directly)}
            cells: list[ReportCell] = []
            completed = 0
            for _, step in steps:
                tries = attempts.get((user_id, step.id), [])
                attended = attendance.get((user_id, step.id))
                passed = any(a.passed for a in tries)
                if step.id in assigned and attended and (passed or not step.has_quiz):
                    completed += 1
                cells.append(
                    ReportCell(
                        step_id=step.id,
                        assigned=step.id in assigned,
                        attended_at=attended,
                        best_score=max((a.score for a in tries), default=None),
                        passed=passed,
                        attempts=tries,
                    )
                )
            people.append(
                ReportPerson(
                    user_id=user_id,
                    name=user.display_name or user.email or str(user_id),
                    email=user.email,
                    area_name=", ".join(areas[m.area_id].name for m in mine if m.area_id in areas),
                    role_name=(
                        ", ".join(roles[m.role_id].name for m in mine if m.role_id in roles)
                        if mine
                        else None
                    ),
                    hire_date=hire_dates.get(user_id),
                    completed_steps=completed,
                    total_steps=len(assigned),
                    cells=cells,
                    assigned_directly=assigned_directly,
                    in_audience=bool(mine),
                )
            )
        people.sort(key=lambda p: p.name.casefold())
        return RouteReport(
            route=route,
            steps=[
                ReportStep(step.id, step.title, section.title, step.has_quiz)
                for section, step in steps
            ],
            people=people,
        )
