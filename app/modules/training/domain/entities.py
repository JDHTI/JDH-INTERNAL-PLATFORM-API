"""Training routes and the pure rules that decide what each person sees and has done.

- A route has an owner area (the one that edits it) and an audience of areas. The general
  route (the SIG) has no owner, everyone has it, and nobody edits it.
- A section is seen by everyone in the audience when it is ``for_everyone``; otherwise only by
  the members whose area role is listed for it.
- A route can also be assigned to a person directly, whatever their area: they see the whole
  route, every section (2026-11-30).
- Inside a route the steps unlock in order. A step is complete when the person confirmed
  attendance and, if it has a quiz, passed one attempt. The area routes stay locked until the
  general route is complete.
- Platform administrators and moderators preview: they see every section and nothing is locked.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse
from uuid import UUID

from app.core.errors import InvalidInputError

# Kinds of step. ``sig`` points to a SIG module and only exists in the general route.
DOCUMENTO = "documento"
ENLACE = "enlace"
SIG = "sig"
KINDS = (DOCUMENTO, ENLACE, SIG)
EDITABLE_KINDS = (DOCUMENTO, ENLACE)
SIG_MODULES = ("cultura", "gestion", "sst-cumplimiento")

# Status of a step for one person.
LOCKED = "locked"
AVAILABLE = "available"
ATTENDED = "attended"
COMPLETED = "completed"

MIN_OPTIONS = 2
MAX_OPTIONS = 6
MAX_QUESTIONS = 50
TITLE_MAX = 200
DESCRIPTION_MAX = 2000
URL_MAX = 2000
QUESTION_MAX = 1000
OPTION_MAX = 500
SLUG_MAX = 100


@dataclass
class Question:
    """A multiple choice question; ``correct_index`` never leaves the management views."""

    id: UUID
    text: str
    options: list[str]
    correct_index: int


@dataclass
class Step:
    """What a person reads or opens: a document of the owner area, a link or a SIG module."""

    id: UUID
    section_id: UUID
    position: int
    kind: str
    title: str
    description: str | None = None
    document_id: UUID | None = None
    url: str | None = None
    sig_modulo: str | None = None
    passing_score: int | None = None
    questions: list[Question] = field(default_factory=list)

    @property
    def has_quiz(self) -> bool:
        """Whether the step is evaluated."""

        return bool(self.questions)


@dataclass
class Section:
    """A part of a route (tramo), seen by everyone in the audience or by some area roles."""

    id: UUID
    route_id: UUID
    title: str
    position: int
    for_everyone: bool
    role_ids: list[UUID] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)


@dataclass
class Route:
    """A training route with its audience, sections and steps, in order."""

    id: UUID
    slug: str
    title: str
    description: str | None
    owner_area_id: UUID | None
    is_general: bool
    published: bool
    created_at: datetime
    updated_at: datetime
    audience_area_ids: list[UUID] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)

    def steps(self) -> list[tuple[Section, Step]]:
        """Every step of the route with its section, in order."""

        return [(section, step) for section in self.sections for step in section.steps]

    def section(self, section_id: UUID) -> Section | None:
        """The section with this identifier, if it is in the route."""

        return next((s for s in self.sections if s.id == section_id), None)

    def step(self, step_id: UUID) -> tuple[Section, Step] | None:
        """The step with this identifier and its section, if it is in the route."""

        return next(((s, st) for s, st in self.steps() if st.id == step_id), None)


@dataclass(frozen=True)
class Membership:
    """A person's membership in one area, with their role there."""

    area_id: UUID
    role_id: UUID


@dataclass(frozen=True)
class Attempt:
    """One graded attempt at a step's quiz."""

    id: UUID
    user_id: UUID
    step_id: UUID
    answers: list[int]
    score: int
    passed: bool
    correct_count: int
    total: int
    created_at: datetime


@dataclass(frozen=True)
class Grade:
    """The result of grading some answers."""

    score: int
    passed: bool
    correct_count: int
    total: int


@dataclass(frozen=True)
class StepProgress:
    """Where one person is on one step."""

    section: Section
    step: Step
    status: str
    attended_at: datetime | None
    completed_at: datetime | None
    best_score: int | None


# --- Who sees what ---


def in_audience(route: Route, memberships: Iterable[Membership]) -> bool:
    """Whether the person is a member of an area of the route's audience."""

    audience = set(route.audience_area_ids)
    return any(m.area_id in audience for m in memberships)


def is_assigned(route: Route, memberships: Iterable[Membership], direct: bool = False) -> bool:
    """Whether the person has the route: everyone has the general route; otherwise a member
    of an audience area, or someone it was assigned to directly."""

    return route.is_general or direct or in_audience(route, memberships)


def sees_section(
    route: Route,
    section: Section,
    memberships: Iterable[Membership],
    preview: bool = False,
    direct: bool = False,
) -> bool:
    """Whether the person sees a section of the route.

    Args:
        route (Route): The route.
        section (Section): One of its sections.
        memberships (Iterable[Membership]): The person's areas and roles.
        preview (bool): Platform administrator or moderator: every section.
        direct (bool): The route was assigned to the person directly: every section, whatever
            their areas and roles (it wins over the assignment by area).

    Returns:
        bool: Everyone sees the general route; otherwise a member of an audience area sees a
            ``for_everyone`` section, or one that lists their role in that area.
    """

    if preview or direct or route.is_general:
        return True
    audience = set(route.audience_area_ids)
    mine = [m for m in memberships if m.area_id in audience]
    if not mine:
        return False
    return section.for_everyone or any(m.role_id in section.role_ids for m in mine)


def visible_steps(
    route: Route, memberships: Iterable[Membership], preview: bool = False, direct: bool = False
) -> list[tuple[Section, Step]]:
    """The steps the person sees in the route, in order."""

    memberships = list(memberships)
    return [
        (section, step)
        for section in route.sections
        if sees_section(route, section, memberships, preview, direct)
        for step in section.steps
    ]


# --- Progress ---


def completed_at(
    step: Step, attended_at: datetime | None, attempts: Sequence[Attempt]
) -> datetime | None:
    """When the step became complete: attendance and, with a quiz, the first passed attempt."""

    if attended_at is None:
        return None
    if not step.has_quiz:
        return attended_at
    passed = [a.created_at for a in attempts if a.passed]
    return min(passed) if passed else None


def progress(
    route: Route,
    memberships: Iterable[Membership],
    attendance: Mapping[UUID, datetime],
    attempts: Mapping[UUID, Sequence[Attempt]],
    *,
    preview: bool = False,
    route_locked: bool = False,
    direct: bool = False,
) -> list[StepProgress]:
    """Where the person is on each step they see, in order.

    Args:
        route (Route): The route.
        memberships (Iterable[Membership]): The person's areas and roles.
        attendance (Mapping[UUID, datetime]): Step -> when the person confirmed attendance.
        attempts (Mapping[UUID, Sequence[Attempt]]): Step -> the person's attempts.
        preview (bool): Administrator or moderator: nothing is locked.
        route_locked (bool): The whole route waits for another (the general one).
        direct (bool): Assigned to the person directly: they see every section.

    Returns:
        list[StepProgress]: A complete step is ``completed``. Any other step is ``locked`` while
            the route is locked or an earlier step is incomplete; otherwise ``attended`` once
            attendance is confirmed, or ``available``.
    """

    blocked = route_locked and not preview
    result: list[StepProgress] = []
    for section, step in visible_steps(route, memberships, preview, direct):
        attended = attendance.get(step.id)
        tries = attempts.get(step.id, ())
        done = completed_at(step, attended, tries)
        if done is not None:
            status = COMPLETED
        elif blocked:
            status = LOCKED
        else:
            status = ATTENDED if attended is not None else AVAILABLE
        result.append(
            StepProgress(
                section=section,
                step=step,
                status=status,
                attended_at=attended,
                completed_at=done,
                best_score=max((a.score for a in tries), default=None),
            )
        )
        if done is None and not preview:
            blocked = True
    return result


def is_complete(steps: Iterable[StepProgress]) -> bool:
    """Whether every step is complete (a route with nothing to see is complete)."""

    return all(p.status == COMPLETED for p in steps)


# --- Grading ---


def grade(questions: Sequence[Question], answers: Sequence[int], passing_score: int) -> Grade:
    """Grade one option index per question, in question order.

    Args:
        questions (Sequence[Question]): The quiz.
        answers (Sequence[int]): The chosen option of each question.
        passing_score (int): Lowest passing score, 0 to 100.

    Returns:
        Grade: Score from 0 to 100, rounded half up, and whether it passes.

    Raises:
        InvalidInputError: When the number of answers is not the number of questions, or an
            index is out of range.
    """

    if len(answers) != len(questions):
        raise InvalidInputError(
            f"Se esperaban {len(questions)} respuestas y llegaron {len(answers)}"
        )
    correct = 0
    for number, (question, answer) in enumerate(zip(questions, answers, strict=True), start=1):
        if not 0 <= answer < len(question.options):
            raise InvalidInputError(f"La respuesta de la pregunta {number} no es una opción")
        correct += answer == question.correct_index
    total = len(questions)
    score = (200 * correct + total) // (2 * total) if total else 0
    return Grade(score=score, passed=score >= passing_score, correct_count=correct, total=total)


# --- Validation ---


def clean_title(value: str, field_name: str = "título", max_length: int = TITLE_MAX) -> str:
    """Collapse whitespace and reject a blank or oversized text."""

    cleaned = " ".join(value.split())
    if not cleaned:
        raise InvalidInputError(f"El {field_name} no puede estar vacío")
    if len(cleaned) > max_length:
        raise InvalidInputError(f"El {field_name} admite máximo {max_length} caracteres")
    return cleaned


def clean_description(value: str | None) -> str | None:
    """An optional description: blank becomes ``None``."""

    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if len(cleaned) > DESCRIPTION_MAX:
        raise InvalidInputError(f"La descripción admite máximo {DESCRIPTION_MAX} caracteres")
    return cleaned


def clean_url(value: str | None) -> str:
    """An http(s) link with a host."""

    cleaned = (value or "").strip()
    if not cleaned:
        raise InvalidInputError("El enlace es obligatorio")
    if len(cleaned) > URL_MAX:
        raise InvalidInputError(f"El enlace admite máximo {URL_MAX} caracteres")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise InvalidInputError("El enlace debe empezar por http:// o https://")
    return cleaned


@dataclass(frozen=True)
class QuizQuestion:
    """A question as management writes it."""

    text: str
    options: list[str]
    correct_index: int


def clean_quiz(
    passing_score: int | None, questions: Sequence[QuizQuestion]
) -> tuple[int | None, list[QuizQuestion]]:
    """Validate a whole quiz; ``None`` with no questions removes it.

    Raises:
        InvalidInputError: A score without questions or the other way around, a score outside
            0-100, a question with fewer than 2 or more than 6 options, a blank text or a
            ``correct_index`` out of range.
    """

    if passing_score is None and not questions:
        return None, []
    if passing_score is None:
        raise InvalidInputError("Una evaluación necesita un puntaje mínimo")
    if not questions:
        raise InvalidInputError("Una evaluación necesita al menos una pregunta")
    if not 0 <= passing_score <= 100:
        raise InvalidInputError("El puntaje mínimo va de 0 a 100")
    if len(questions) > MAX_QUESTIONS:
        raise InvalidInputError(f"Una evaluación admite máximo {MAX_QUESTIONS} preguntas")
    cleaned: list[QuizQuestion] = []
    for number, question in enumerate(questions, start=1):
        text = clean_title(question.text, f"texto de la pregunta {number}", QUESTION_MAX)
        if not MIN_OPTIONS <= len(question.options) <= MAX_OPTIONS:
            raise InvalidInputError(
                f"La pregunta {number} debe tener entre {MIN_OPTIONS} y {MAX_OPTIONS} opciones"
            )
        options = [
            clean_title(option, f"opción de la pregunta {number}", OPTION_MAX)
            for option in question.options
        ]
        if not 0 <= question.correct_index < len(options):
            raise InvalidInputError(f"La respuesta correcta de la pregunta {number} no existe")
        cleaned.append(QuizQuestion(text, options, question.correct_index))
    return passing_score, cleaned


def slugify(value: str) -> str:
    """URL segment of a title: lowercase ASCII words joined by hyphens."""

    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:SLUG_MAX].rstrip("-") or "ruta"


def check_order(current: Iterable[UUID], wanted: Sequence[UUID], what: str) -> list[UUID]:
    """The new order when it names exactly the current items, each once."""

    if len(set(wanted)) != len(wanted) or set(wanted) != set(current):
        raise InvalidInputError(f"El orden debe incluir cada {what} una sola vez")
    return list(wanted)
