"""Commands and results of the training use cases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from app.modules.training.domain.entities import (
    COMPLETED,
    Attempt,
    Question,
    QuizQuestion,
    Route,
    Section,
    StepProgress,
)
from app.modules.training.domain.ports import AreaInfo, DocumentRef, RoleInfo

# --- Learner ---


@dataclass(frozen=True)
class RouteProgress:
    """A route as one person follows it: only the steps they see."""

    route: Route
    owner_area: AreaInfo | None
    locked: bool
    steps: list[StepProgress]
    # Assigned to the person directly: they see every section.
    assigned_directly: bool = False

    @property
    def total_steps(self) -> int:
        """Steps the person sees."""

        return len(self.steps)

    @property
    def completed_steps(self) -> int:
        """Steps the person completed."""

        return sum(p.status == COMPLETED for p in self.steps)

    def sections(self) -> list[tuple[Section, list[StepProgress]]]:
        """The sections the person sees, each with its steps; empty ones left out."""

        grouped: dict[UUID, tuple[Section, list[StepProgress]]] = {}
        for p in self.steps:
            grouped.setdefault(p.section.id, (p.section, []))[1].append(p)
        return list(grouped.values())


@dataclass(frozen=True)
class MyTraining:
    """Everything a person has to follow."""

    preview: bool
    general: RouteProgress | None
    routes: list[RouteProgress]


@dataclass(frozen=True)
class StepDetail:
    """One step for the person following it."""

    progress: StepProgress
    route: Route
    document: DocumentRef | None
    # Without ``correct_index`` in the response; empty without a quiz or before attendance.
    questions: list[Question]
    attempts: list[Attempt]
    previous_step_id: UUID | None
    next_step_id: UUID | None


# --- Management ---


@dataclass(frozen=True)
class RouteCommand:
    """Fields of a route; ``fields`` says which ones a PATCH sends."""

    fields: frozenset[str]
    title: str | None = None
    description: str | None = None
    audience_area_slugs: list[str] | None = None
    published: bool | None = None
    # Only the general manager names the owner area when creating a route.
    owner_area_slug: str | None = None


@dataclass(frozen=True)
class SectionCommand:
    """Fields of a section; ``fields`` says which ones a PATCH sends."""

    fields: frozenset[str]
    title: str | None = None
    for_everyone: bool | None = None
    role_ids: list[UUID] | None = None


@dataclass(frozen=True)
class StepCommand:
    """Fields of a step; ``fields`` says which ones a PATCH sends."""

    fields: frozenset[str]
    kind: str | None = None
    title: str | None = None
    description: str | None = None
    document_id: UUID | None = None
    url: str | None = None


@dataclass(frozen=True)
class QuizCommand:
    """A whole quiz; ``None`` with no questions removes it."""

    passing_score: int | None
    questions: list[QuizQuestion] = field(default_factory=list)


@dataclass(frozen=True)
class RoleView:
    """A role of a section with its area."""

    role: RoleInfo
    area: AreaInfo


@dataclass(frozen=True)
class RouteAdminView:
    """A route as its owner area manages it."""

    route: Route
    audience: list[AreaInfo]
    roles: dict[UUID, RoleView]
    documents: dict[UUID, DocumentRef]
    attendance: dict[UUID, int]
    # People the route is assigned to directly.
    assignee_count: int = 0
    owner_area: AreaInfo | None = None

    @property
    def section_count(self) -> int:
        """Sections of the route."""

        return len(self.route.sections)

    @property
    def step_count(self) -> int:
        """Steps of the route."""

        return len(self.route.steps())


@dataclass(frozen=True)
class AreaOption:
    """An area with its roles, for the audience and section pickers."""

    area: AreaInfo
    roles: list[RoleInfo]


@dataclass(frozen=True)
class ReportStep:
    """A column of the report."""

    id: UUID
    title: str
    section_title: str
    has_quiz: bool


@dataclass(frozen=True)
class ReportCell:
    """One person on one step."""

    step_id: UUID
    assigned: bool
    attended_at: datetime | None
    best_score: int | None
    passed: bool
    attempts: list[Attempt]


@dataclass(frozen=True)
class ReportPerson:
    """A row of the report: a member of the audience."""

    user_id: UUID
    name: str
    email: str | None
    # The audience areas and roles; ``""`` and ``None`` for someone assigned only directly.
    area_name: str
    role_name: str | None
    hire_date: date | None
    completed_steps: int
    total_steps: int
    cells: list[ReportCell]
    assigned_directly: bool = False
    in_audience: bool = True


@dataclass(frozen=True)
class AssigneeView:
    """A person a route is assigned to directly."""

    user_id: UUID
    name: str
    email: str | None
    assigned_by: str
    assigned_at: datetime


@dataclass(frozen=True)
class RouteReport:
    """Attendance and evaluation of each member of the audience on each step."""

    route: Route
    steps: list[ReportStep]
    people: list[ReportPerson]
