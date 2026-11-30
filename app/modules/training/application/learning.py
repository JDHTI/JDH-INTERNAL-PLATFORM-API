"""What a person follows: their routes, a step, attendance, quiz attempts and the document.

Rules:
- Everyone has the general route. An area route is listed when it is published and the person
  sees at least one step of it: as a member of an area of its audience (the sections for
  everyone and those of their role), or because it was assigned to them directly (every
  section).
- Platform administrators and moderators preview: every published route and every section,
  nothing locked. Their attendance and attempts are recorded like anyone else's.
- A step that is not assigned to the person, or whose route is unpublished, answers 404. A
  locked one answers 409.
- The API grades the quiz and keeps every attempt. The correct answer never leaves it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

from app.core.errors import ConflictError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.training.application.dto import MyTraining, RouteProgress, StepDetail
from app.modules.training.domain.entities import (
    DOCUMENTO,
    LOCKED,
    Attempt,
    Membership,
    Route,
    StepProgress,
    grade,
    is_assigned,
    is_complete,
    progress,
    visible_steps,
)
from app.modules.training.domain.ports import (
    AreaDirectory,
    DownloadLink,
    TrainingDocuments,
    TrainingRepository,
)

_NOT_ASSIGNED = "Este paso no está en tu ruta de formación"
_LOCKED = "Este paso se desbloquea al completar los anteriores"
_ROUTE_LOCKED = "Esta ruta se desbloquea al completar la inducción general"


@dataclass(frozen=True)
class _Located:
    training: MyTraining
    route: RouteProgress
    index: int

    @property
    def step(self) -> StepProgress:
        return self.route.steps[self.index]


class TrainingLearnerService:
    """Coordinate what each person follows and records."""

    def __init__(
        self,
        repository: TrainingRepository,
        areas: AreaDirectory,
        documents: TrainingDocuments,
    ) -> None:
        """Create the service with its ports.

        Args:
            repository (TrainingRepository): Routes, attendance and attempts.
            areas (AreaDirectory): Areas, roles and memberships.
            documents (TrainingDocuments): Documents of the Documentos module, without its
                permission.
        """

        self.repository = repository
        self.areas = areas
        self.documents = documents

    # --- Helpers ---

    @staticmethod
    def _previews(principal: Principal) -> bool:
        return principal.is_platform_admin or principal.is_moderator

    async def _training(self, principal: Principal) -> MyTraining:
        preview = self._previews(principal)
        memberships: list[Membership] = (
            [] if preview else await self.areas.memberships(principal.user_id)
        )
        general = await self.repository.general_route()
        direct = await self.repository.routes_assigned_to(principal.user_id)
        candidates = [
            route
            for route in await self.repository.published_area_routes()
            if preview or is_assigned(route, memberships, route.id in direct)
        ]
        routes = [general, *candidates] if general else candidates
        step_ids = [
            step.id
            for route in routes
            for _, step in visible_steps(route, memberships, preview, route.id in direct)
        ]
        attendance = await self.repository.attendance_of(principal.user_id, step_ids)
        attempts: dict[UUID, list[Attempt]] = defaultdict(list)
        for attempt in await self.repository.attempts_of(principal.user_id, step_ids):
            attempts[attempt.step_id].append(attempt)
        names = {area.id: area for area in await self.areas.areas()}

        def follow(route: Route, locked: bool) -> RouteProgress:
            assigned_directly = route.id in direct
            steps = progress(
                route,
                memberships,
                attendance,
                attempts,
                preview=preview,
                route_locked=locked,
                direct=assigned_directly,
            )
            return RouteProgress(
                route=route,
                owner_area=names.get(route.owner_area_id) if route.owner_area_id else None,
                locked=locked and not preview,
                steps=steps,
                assigned_directly=assigned_directly,
            )

        general_progress = follow(general, False) if general else None
        waiting = general_progress is not None and not is_complete(general_progress.steps)
        followed = [follow(route, waiting) for route in candidates]
        return MyTraining(
            preview=preview,
            general=general_progress,
            routes=[r for r in followed if r.steps],
        )

    async def _locate(self, step_id: UUID, principal: Principal) -> _Located:
        training = await self._training(principal)
        routes = [training.general, *training.routes] if training.general else training.routes
        for route in routes:
            for index, p in enumerate(route.steps):
                if p.step.id == step_id:
                    return _Located(training, route, index)
        raise NotFoundError(_NOT_ASSIGNED)

    async def _unlocked(self, step_id: UUID, principal: Principal) -> _Located:
        located = await self._locate(step_id, principal)
        if located.step.status == LOCKED:
            raise ConflictError(_ROUTE_LOCKED if located.route.locked else _LOCKED)
        return located

    # --- Use cases ---

    async def my_training(self, principal: Principal) -> MyTraining:
        """The general route and the area routes of the caller, with their progress.

        Args:
            principal (Principal): The caller.

        Returns:
            MyTraining: ``general`` is ``None`` only when the seed is missing; ``routes`` are
                ordered by title.
        """

        return await self._training(principal)

    async def step(self, step_id: UUID, principal: Principal) -> StepDetail:
        """One step of the caller's routes.

        Args:
            step_id (UUID): The step.
            principal (Principal): The caller.

        Returns:
            StepDetail: The step with its target, its quiz once attendance is confirmed, the
                caller's attempts (newest first) and its neighbours among the steps they see.
        """

        located = await self._unlocked(step_id, principal)
        current = located.step
        step = current.step
        document = (
            await self.documents.get(step.document_id, principal)
            if step.kind == DOCUMENTO and step.document_id
            else None
        )
        attempts = await self.repository.attempts_of(principal.user_id, [step.id])
        steps = located.route.steps
        return StepDetail(
            progress=current,
            route=located.route.route,
            document=document,
            questions=list(step.questions) if current.attended_at else [],
            attempts=attempts,
            previous_step_id=steps[located.index - 1].step.id if located.index > 0 else None,
            next_step_id=(
                steps[located.index + 1].step.id if located.index + 1 < len(steps) else None
            ),
        )

    async def confirm_attendance(self, step_id: UUID, principal: Principal) -> StepProgress:
        """Record that the caller attended a step; a repeat keeps the first time.

        Args:
            step_id (UUID): The step.
            principal (Principal): The caller.

        Returns:
            StepProgress: The step after confirming.
        """

        await self._unlocked(step_id, principal)
        await self.repository.confirm_attendance(principal.user_id, step_id)
        return (await self._locate(step_id, principal)).step

    async def submit_attempt(
        self, step_id: UUID, answers: list[int], principal: Principal
    ) -> Attempt:
        """Grade the caller's answers to a step's quiz and keep the attempt.

        Args:
            step_id (UUID): The step.
            answers (list[int]): One option index per question, in question order.
            principal (Principal): The caller.

        Returns:
            Attempt: The graded attempt.

        Raises:
            ConflictError: The step is locked, attendance is not confirmed yet, or it has no
                quiz.
            InvalidInputError: Answers that do not match the questions.
        """

        located = await self._unlocked(step_id, principal)
        current = located.step
        if current.attended_at is None:
            raise ConflictError("Confirma la asistencia antes de presentar la evaluación")
        step = current.step
        if not step.has_quiz or step.passing_score is None:
            raise ConflictError("Este paso no tiene evaluación")
        result = grade(step.questions, answers, step.passing_score)
        return await self.repository.add_attempt(
            principal.user_id,
            step.id,
            answers,
            result.score,
            result.passed,
            result.correct_count,
            result.total,
        )

    async def download_link(self, step_id: UUID, principal: Principal) -> DownloadLink:
        """A signed link to the document of a step, without the ``documentos`` permission.

        Args:
            step_id (UUID): The step.
            principal (Principal): The caller; the step must be assigned and unlocked.

        Returns:
            DownloadLink: The same link as ``/documents/{id}/download-url``.
        """

        step = (await self._unlocked(step_id, principal)).step.step
        if step.kind != DOCUMENTO or step.document_id is None:
            raise NotFoundError("Este paso no tiene un documento")
        return await self.documents.download_link(step.document_id, principal)
