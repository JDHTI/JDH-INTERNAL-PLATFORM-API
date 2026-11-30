"""Contracts the training use cases need from the outside."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.training.domain.entities import Attempt, Membership, QuizQuestion, Route


@dataclass(frozen=True)
class AreaInfo:
    """An area as the training module shows it."""

    id: UUID
    slug: str
    name: str


@dataclass(frozen=True)
class RoleInfo:
    """An area role as the training module shows it."""

    id: UUID
    area_id: UUID
    name: str


@dataclass(frozen=True)
class Member:
    """A person in an area with their role there."""

    user_id: UUID
    area_id: UUID
    role_id: UUID


@dataclass(frozen=True)
class DocumentRef:
    """The part of a document of the Documentos module a step shows."""

    id: UUID
    area_id: UUID
    name: str
    extension: str
    size_bytes: int


@dataclass(frozen=True)
class DownloadLink:
    """A signed link to a document."""

    url: str
    filename: str
    expires_in: int


@dataclass(frozen=True)
class DocumentSearchPage:
    """A page of documents of the Documentos module (their own entities, shown as they are)."""

    items: list[Any]
    total: int
    page: int
    size: int
    pages: int


@dataclass(frozen=True)
class Person:
    """A platform user as the report shows them."""

    id: UUID
    email: str | None
    display_name: str | None
    is_active: bool


@dataclass(frozen=True)
class Assignment:
    """A route assigned to one person directly."""

    route_id: UUID
    user_id: UUID
    assigned_by: str
    assigned_at: datetime


@dataclass(frozen=True)
class StepFields:
    """The editable fields of a step, already validated."""

    kind: str
    title: str
    description: str | None
    document_id: UUID | None
    url: str | None


class AreaDirectory(Protocol):
    """Areas, roles and memberships, read without the areas module's tables."""

    async def areas(self) -> list[AreaInfo]:
        """Every area, in display order."""
        ...

    async def area_by_slug(self, slug: str) -> AreaInfo | None:
        """The area with this slug."""
        ...

    async def roles(self) -> list[RoleInfo]:
        """Every role of every area."""
        ...

    async def memberships(self, user_id: UUID) -> list[Membership]:
        """The areas where the user is a member, with their role (an area responsible
        without a role there is not a member)."""
        ...

    async def members(self, area_ids: Iterable[UUID]) -> list[Member]:
        """The members of these areas."""
        ...


class AreaAccess(Protocol):
    """Module permissions of the areas module."""

    async def authorize(
        self, slug: str, principal: Principal, module: str | None = None, action: str = "read"
    ) -> object:
        """Raise 404 for an unknown area and 403 without ``action`` on ``module`` there."""
        ...

    async def allows(
        self, principal: Principal, area_slug: str | None, module: str, action: str = "read"
    ) -> bool:
        """Whether the caller holds ``action`` on ``module`` in the area."""
        ...


class TrainingDocuments(Protocol):
    """Documents of the Documentos module, opened without its ``documentos`` permission."""

    async def get(self, document_id: UUID, principal: Principal) -> DocumentRef | None:
        """The document, or ``None`` when it does not exist."""
        ...

    async def download_link(self, document_id: UUID, principal: Principal) -> DownloadLink:
        """The same signed link as ``/documents/{id}/download-url``."""
        ...

    async def search(
        self, area_slug: str, text: str | None, page: int, size: int, principal: Principal
    ) -> DocumentSearchPage:
        """The documents of one area, as ``/documents/search`` pages them."""
        ...


class People(Protocol):
    """Users of the platform and their hire date in the employee directory."""

    async def get_users(self, user_ids: Iterable[UUID]) -> dict[UUID, Person]:
        """Several users at once."""
        ...

    async def hire_dates(self, user_ids: list[UUID]) -> dict[UUID, date | None]:
        """The hire date of the employee of each user (users without one left out)."""
        ...

    async def search(self, query: str, limit: int) -> list[Person]:
        """Active users whose name or email contains the text, by name."""
        ...


class TrainingRepository(Protocol):
    """Persistence of routes, attendance and attempts; each operation owns its transaction."""

    async def general_route(self) -> Route | None:
        """The general route with its sections and steps."""
        ...

    async def published_area_routes(self) -> list[Route]:
        """Every published route that is not the general one."""
        ...

    async def routes_of_area(self, owner_area_id: UUID) -> list[Route]:
        """The routes an area owns, ordered by title."""
        ...

    async def area_routes(self) -> list[Route]:
        """Every route that is not the general one, published or not, ordered by title."""
        ...

    async def get_route(self, route_id: UUID) -> Route | None:
        """One route with its audience, sections, steps and questions."""
        ...

    async def route_of_section(self, section_id: UUID) -> UUID | None:
        """The route a section belongs to."""
        ...

    async def route_of_step(self, step_id: UUID) -> UUID | None:
        """The route a step belongs to."""
        ...

    async def slug_taken(self, slug: str) -> bool:
        """Whether a route already uses the slug."""
        ...

    async def create_route(
        self,
        slug: str,
        title: str,
        description: str | None,
        owner_area_id: UUID,
        audience_area_ids: Sequence[UUID],
        created_by: str,
    ) -> UUID:
        """Store an unpublished route and return its identifier."""
        ...

    async def update_route(
        self,
        route_id: UUID,
        title: str,
        description: str | None,
        published: bool,
        audience_area_ids: Sequence[UUID],
        section_roles: dict[UUID, list[UUID]],
    ) -> None:
        """Replace the header and audience, and the roles of the sections given."""
        ...

    async def delete_route(self, route_id: UUID) -> None:
        """Delete a route with everything inside; 409 when a step has attendance."""
        ...

    async def add_section(
        self, route_id: UUID, title: str, for_everyone: bool, role_ids: Sequence[UUID]
    ) -> UUID:
        """Append a section at the end of the route."""
        ...

    async def update_section(
        self, section_id: UUID, title: str, for_everyone: bool, role_ids: Sequence[UUID]
    ) -> None:
        """Replace a section's title, audience flag and roles."""
        ...

    async def delete_section(self, section_id: UUID) -> None:
        """Delete a section with its steps; 409 when a step has attendance."""
        ...

    async def order_sections(self, route_id: UUID, section_ids: Sequence[UUID]) -> None:
        """Number the sections of a route in this order."""
        ...

    async def add_step(self, section_id: UUID, fields: StepFields) -> UUID:
        """Append a step at the end of the section."""
        ...

    async def update_step(self, step_id: UUID, fields: StepFields) -> None:
        """Replace a step's editable fields."""
        ...

    async def delete_step(self, step_id: UUID) -> None:
        """Delete a step with its quiz; 409 when it has attendance."""
        ...

    async def order_steps(self, section_id: UUID, step_ids: Sequence[UUID]) -> None:
        """Number the steps of a section in this order."""
        ...

    async def replace_quiz(
        self, step_id: UUID, passing_score: int | None, questions: Sequence[QuizQuestion]
    ) -> None:
        """Replace the whole quiz of a step; earlier attempts stay."""
        ...

    async def attendance_counts(self, step_ids: Iterable[UUID]) -> dict[UUID, int]:
        """How many people confirmed attendance on each step."""
        ...

    async def attendance_of(self, user_id: UUID, step_ids: Iterable[UUID]) -> dict[UUID, datetime]:
        """When the user confirmed attendance on each of these steps."""
        ...

    async def attempts_of(self, user_id: UUID, step_ids: Iterable[UUID]) -> list[Attempt]:
        """The user's attempts on these steps, newest first."""
        ...

    async def confirm_attendance(self, user_id: UUID, step_id: UUID) -> datetime:
        """Record attendance once; a repeat keeps (and returns) the first time."""
        ...

    async def add_attempt(
        self,
        user_id: UUID,
        step_id: UUID,
        answers: Sequence[int],
        score: int,
        passed: bool,
        correct_count: int,
        total: int,
    ) -> Attempt:
        """Store a graded attempt."""
        ...

    async def step_attendance(self, step_ids: Iterable[UUID]) -> list[tuple[UUID, UUID, datetime]]:
        """Every attendance on these steps: user, step and when."""
        ...

    async def step_attempts(self, step_ids: Iterable[UUID]) -> list[Attempt]:
        """Every attempt on these steps, oldest first."""
        ...

    async def routes_assigned_to(self, user_id: UUID) -> set[UUID]:
        """The routes assigned to the user directly."""
        ...

    async def assignments(self, route_id: UUID) -> list[Assignment]:
        """The people a route is assigned to directly."""
        ...

    async def assignment_counts(self, route_ids: Iterable[UUID]) -> dict[UUID, int]:
        """How many people each route is assigned to directly."""
        ...

    async def assign(self, route_id: UUID, user_ids: Sequence[UUID], assigned_by: str) -> None:
        """Assign the route to these people; someone already assigned keeps their assignment."""
        ...

    async def unassign(self, route_id: UUID, user_id: UUID) -> None:
        """Remove a direct assignment; attendance and attempts stay."""
        ...
