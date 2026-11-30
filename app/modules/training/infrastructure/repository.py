"""PostgreSQL implementation of the training repository."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.training.domain.entities import (
    Attempt,
    Question,
    QuizQuestion,
    Route,
    Section,
    Step,
)
from app.modules.training.domain.ports import Assignment, StepFields
from app.modules.training.infrastructure.models import (
    TrainingAttemptModel,
    TrainingAttendanceModel,
    TrainingQuestionModel,
    TrainingRouteAreaModel,
    TrainingRouteModel,
    TrainingRouteUserModel,
    TrainingSectionModel,
    TrainingSectionRoleModel,
    TrainingStepModel,
)

_ATTENDED = "Alguien ya confirmó asistencia: despublica la ruta en lugar de borrarla"


def _attempt(m: TrainingAttemptModel) -> Attempt:
    return Attempt(
        id=m.id,
        user_id=m.user_id,
        step_id=m.step_id,
        answers=list(m.answers),
        score=m.score,
        passed=m.passed,
        correct_count=m.correct_count,
        total=m.total,
        created_at=m.created_at,
    )


class SqlAlchemyTrainingRepository:
    """Persist routes, attendance and attempts; each operation owns its transaction."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared engine and session factory.
        """

        self.database = database

    # --- Loading ---

    async def _routes(self, session: AsyncSession, *conditions) -> list[Route]:
        models = (
            (
                await session.execute(
                    select(TrainingRouteModel)
                    .where(*conditions)
                    .order_by(func.lower(TrainingRouteModel.title), TrainingRouteModel.id)
                )
            )
            .scalars()
            .all()
        )
        if not models:
            return []
        route_ids = [m.id for m in models]

        audience: dict[UUID, list[UUID]] = defaultdict(list)
        for route_id, area_id in await session.execute(
            select(TrainingRouteAreaModel.route_id, TrainingRouteAreaModel.area_id).where(
                TrainingRouteAreaModel.route_id.in_(route_ids)
            )
        ):
            audience[route_id].append(area_id)

        section_models = (
            (
                await session.execute(
                    select(TrainingSectionModel)
                    .where(TrainingSectionModel.route_id.in_(route_ids))
                    .order_by(TrainingSectionModel.position, TrainingSectionModel.created_at)
                )
            )
            .scalars()
            .all()
        )
        section_ids = [s.id for s in section_models]
        roles: dict[UUID, list[UUID]] = defaultdict(list)
        step_models: list[TrainingStepModel] = []
        questions: dict[UUID, list[Question]] = defaultdict(list)
        if section_ids:
            for section_id, role_id in await session.execute(
                select(TrainingSectionRoleModel.section_id, TrainingSectionRoleModel.role_id)
                .where(TrainingSectionRoleModel.section_id.in_(section_ids))
                .order_by(TrainingSectionRoleModel.role_id)
            ):
                roles[section_id].append(role_id)
            step_models = list(
                (
                    await session.execute(
                        select(TrainingStepModel)
                        .where(TrainingStepModel.section_id.in_(section_ids))
                        .order_by(TrainingStepModel.position, TrainingStepModel.created_at)
                    )
                )
                .scalars()
                .all()
            )
        step_ids = [s.id for s in step_models]
        if step_ids:
            for q in (
                await session.execute(
                    select(TrainingQuestionModel)
                    .where(TrainingQuestionModel.step_id.in_(step_ids))
                    .order_by(TrainingQuestionModel.position)
                )
            ).scalars():
                questions[q.step_id].append(
                    Question(
                        id=q.id, text=q.text, options=list(q.options), correct_index=q.correct_index
                    )
                )

        steps: dict[UUID, list[Step]] = defaultdict(list)
        for s in step_models:
            steps[s.section_id].append(
                Step(
                    id=s.id,
                    section_id=s.section_id,
                    position=s.position,
                    kind=s.kind,
                    title=s.title,
                    description=s.description,
                    document_id=s.document_id,
                    url=s.url,
                    sig_modulo=s.sig_modulo,
                    passing_score=s.passing_score,
                    questions=questions.get(s.id, []),
                )
            )
        sections: dict[UUID, list[Section]] = defaultdict(list)
        for s in section_models:
            sections[s.route_id].append(
                Section(
                    id=s.id,
                    route_id=s.route_id,
                    title=s.title,
                    position=s.position,
                    for_everyone=s.for_everyone,
                    role_ids=roles.get(s.id, []),
                    steps=steps.get(s.id, []),
                )
            )
        return [
            Route(
                id=m.id,
                slug=m.slug,
                title=m.title,
                description=m.description,
                owner_area_id=m.owner_area_id,
                is_general=m.is_general,
                published=m.published,
                created_at=m.created_at,
                updated_at=m.updated_at,
                audience_area_ids=audience.get(m.id, []),
                sections=sections.get(m.id, []),
            )
            for m in models
        ]

    async def general_route(self) -> Route | None:
        """The general route with its sections and steps.

        Returns:
            Route | None: The route, or ``None`` when the seed is missing.
        """

        async with self.database.session_factory() as session:
            routes = await self._routes(session, TrainingRouteModel.is_general.is_(True))
            return routes[0] if routes else None

    async def published_area_routes(self) -> list[Route]:
        """Every published route that is not the general one.

        Returns:
            list[Route]: Routes ordered by title.
        """

        async with self.database.session_factory() as session:
            return await self._routes(
                session,
                TrainingRouteModel.is_general.is_(False),
                TrainingRouteModel.published.is_(True),
            )

    async def routes_of_area(self, owner_area_id: UUID) -> list[Route]:
        """The routes an area owns.

        Args:
            owner_area_id (UUID): The owner area.

        Returns:
            list[Route]: Routes ordered by title.
        """

        async with self.database.session_factory() as session:
            return await self._routes(session, TrainingRouteModel.owner_area_id == owner_area_id)

    async def area_routes(self) -> list[Route]:
        """Every route that is not the general one, published or not.

        Returns:
            list[Route]: Routes ordered by title.
        """

        async with self.database.session_factory() as session:
            return await self._routes(session, TrainingRouteModel.is_general.is_(False))

    async def get_route(self, route_id: UUID) -> Route | None:
        """One route with its audience, sections, steps and questions.

        Args:
            route_id (UUID): The route.

        Returns:
            Route | None: The route when it exists.
        """

        async with self.database.session_factory() as session:
            routes = await self._routes(session, TrainingRouteModel.id == route_id)
            return routes[0] if routes else None

    async def route_of_section(self, section_id: UUID) -> UUID | None:
        """The route a section belongs to.

        Args:
            section_id (UUID): The section.

        Returns:
            UUID | None: Its route, or ``None`` when the section does not exist.
        """

        async with self.database.session_factory() as session:
            return await session.scalar(
                select(TrainingSectionModel.route_id).where(TrainingSectionModel.id == section_id)
            )

    async def route_of_step(self, step_id: UUID) -> UUID | None:
        """The route a step belongs to.

        Args:
            step_id (UUID): The step.

        Returns:
            UUID | None: Its route, or ``None`` when the step does not exist.
        """

        async with self.database.session_factory() as session:
            return await session.scalar(
                select(TrainingSectionModel.route_id)
                .join(TrainingStepModel, TrainingStepModel.section_id == TrainingSectionModel.id)
                .where(TrainingStepModel.id == step_id)
            )

    async def slug_taken(self, slug: str) -> bool:
        """Whether a route already uses the slug.

        Args:
            slug (str): Candidate slug.

        Returns:
            bool: ``True`` when it is in use.
        """

        async with self.database.session_factory() as session:
            return bool(
                await session.scalar(select(exists().where(TrainingRouteModel.slug == slug)))
            )

    # --- Writing the structure ---

    @staticmethod
    async def _touch(session: AsyncSession, route_id: UUID) -> None:
        await session.execute(
            update(TrainingRouteModel)
            .where(TrainingRouteModel.id == route_id)
            .values(updated_at=func.now())
        )

    async def create_route(
        self,
        slug: str,
        title: str,
        description: str | None,
        owner_area_id: UUID,
        audience_area_ids: Sequence[UUID],
        created_by: str,
    ) -> UUID:
        """Store an unpublished route.

        Args:
            slug (str): Unique slug.
            title (str): Title.
            description (str | None): Optional description.
            owner_area_id (UUID): The area that edits it.
            audience_area_ids (Sequence[UUID]): Its audience, the owner included.
            created_by (str): Email of the creator.

        Returns:
            UUID: The new route.
        """

        model = TrainingRouteModel(
            slug=slug,
            title=title,
            description=description,
            owner_area_id=owner_area_id,
            created_by=created_by,
        )
        async with self.database.session_factory() as session:
            try:
                session.add(model)
                await session.flush()
                session.add_all(
                    TrainingRouteAreaModel(route_id=model.id, area_id=area_id)
                    for area_id in dict.fromkeys(audience_area_ids)
                )
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("Ya existe una ruta con ese identificador") from exc
            return model.id

    async def update_route(
        self,
        route_id: UUID,
        title: str,
        description: str | None,
        published: bool,
        audience_area_ids: Sequence[UUID],
        section_roles: dict[UUID, list[UUID]],
    ) -> None:
        """Replace the header and audience of a route, and the roles of some sections.

        Args:
            route_id (UUID): The route.
            title (str): Title.
            description (str | None): Description.
            published (bool): Whether learners see it.
            audience_area_ids (Sequence[UUID]): The whole audience.
            section_roles (dict[UUID, list[UUID]]): Section -> its roles, for the sections
                whose roles change (an area left the audience).

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            await session.execute(
                update(TrainingRouteModel)
                .where(TrainingRouteModel.id == route_id)
                .values(
                    title=title,
                    description=description,
                    published=published,
                    updated_at=func.now(),
                )
            )
            await session.execute(
                delete(TrainingRouteAreaModel).where(TrainingRouteAreaModel.route_id == route_id)
            )
            session.add_all(
                TrainingRouteAreaModel(route_id=route_id, area_id=area_id)
                for area_id in dict.fromkeys(audience_area_ids)
            )
            for section_id, role_ids in section_roles.items():
                await self._replace_roles(session, section_id, role_ids)
            await session.commit()

    async def delete_route(self, route_id: UUID) -> None:
        """Delete a route with its sections, steps and quizzes.

        Args:
            route_id (UUID): The route.

        Returns:
            None

        Raises:
            ConflictError: When a step has attendance (its foreign key is RESTRICT).
        """

        async with self.database.session_factory() as session:
            try:
                await session.execute(
                    delete(TrainingRouteModel).where(TrainingRouteModel.id == route_id)
                )
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError(_ATTENDED) from exc

    @staticmethod
    async def _replace_roles(
        session: AsyncSession, section_id: UUID, role_ids: Iterable[UUID]
    ) -> None:
        await session.execute(
            delete(TrainingSectionRoleModel).where(
                TrainingSectionRoleModel.section_id == section_id
            )
        )
        session.add_all(
            TrainingSectionRoleModel(section_id=section_id, role_id=role_id)
            for role_id in dict.fromkeys(role_ids)
        )

    async def add_section(
        self, route_id: UUID, title: str, for_everyone: bool, role_ids: Sequence[UUID]
    ) -> UUID:
        """Append a section at the end of the route.

        Args:
            route_id (UUID): The route.
            title (str): Title.
            for_everyone (bool): Seen by everyone in the audience.
            role_ids (Sequence[UUID]): Area roles that see it.

        Returns:
            UUID: The new section.
        """

        async with self.database.session_factory() as session:
            last = await session.scalar(
                select(func.max(TrainingSectionModel.position)).where(
                    TrainingSectionModel.route_id == route_id
                )
            )
            model = TrainingSectionModel(
                route_id=route_id, title=title, position=(last or 0) + 1, for_everyone=for_everyone
            )
            session.add(model)
            await session.flush()
            await self._replace_roles(session, model.id, role_ids)
            await self._touch(session, route_id)
            await session.commit()
            return model.id

    async def update_section(
        self, section_id: UUID, title: str, for_everyone: bool, role_ids: Sequence[UUID]
    ) -> None:
        """Replace a section's title, audience flag and roles.

        Args:
            section_id (UUID): The section.
            title (str): Title.
            for_everyone (bool): Seen by everyone in the audience.
            role_ids (Sequence[UUID]): Area roles that see it.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            model = await session.get(TrainingSectionModel, section_id)
            model.title = title
            model.for_everyone = for_everyone
            await self._replace_roles(session, section_id, role_ids)
            await self._touch(session, model.route_id)
            await session.commit()

    async def delete_section(self, section_id: UUID) -> None:
        """Delete a section with its steps.

        Args:
            section_id (UUID): The section.

        Returns:
            None

        Raises:
            ConflictError: When a step has attendance.
        """

        async with self.database.session_factory() as session:
            route_id = await session.scalar(
                select(TrainingSectionModel.route_id).where(TrainingSectionModel.id == section_id)
            )
            try:
                await session.execute(
                    delete(TrainingSectionModel).where(TrainingSectionModel.id == section_id)
                )
                await self._renumber_sections(session, route_id)
                await self._touch(session, route_id)
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError(
                    "Alguien ya confirmó asistencia a un paso de este tramo"
                ) from exc

    @staticmethod
    async def _renumber_sections(session: AsyncSession, route_id: UUID) -> None:
        ids = (
            await session.scalars(
                select(TrainingSectionModel.id)
                .where(TrainingSectionModel.route_id == route_id)
                .order_by(TrainingSectionModel.position, TrainingSectionModel.created_at)
            )
        ).all()
        for position, section_id in enumerate(ids, start=1):
            await session.execute(
                update(TrainingSectionModel)
                .where(TrainingSectionModel.id == section_id)
                .values(position=position)
            )

    async def order_sections(self, route_id: UUID, section_ids: Sequence[UUID]) -> None:
        """Number the sections of a route in this order.

        Args:
            route_id (UUID): The route.
            section_ids (Sequence[UUID]): Every section of the route, in the new order.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            for position, section_id in enumerate(section_ids, start=1):
                await session.execute(
                    update(TrainingSectionModel)
                    .where(
                        TrainingSectionModel.id == section_id,
                        TrainingSectionModel.route_id == route_id,
                    )
                    .values(position=position)
                )
            await self._touch(session, route_id)
            await session.commit()

    async def add_step(self, section_id: UUID, fields: StepFields) -> UUID:
        """Append a step at the end of the section.

        Args:
            section_id (UUID): The section.
            fields (StepFields): Kind, title, description and target.

        Returns:
            UUID: The new step.
        """

        async with self.database.session_factory() as session:
            section = await session.get(TrainingSectionModel, section_id)
            last = await session.scalar(
                select(func.max(TrainingStepModel.position)).where(
                    TrainingStepModel.section_id == section_id
                )
            )
            model = TrainingStepModel(
                section_id=section_id,
                position=(last or 0) + 1,
                kind=fields.kind,
                title=fields.title,
                description=fields.description,
                document_id=fields.document_id,
                url=fields.url,
            )
            session.add(model)
            await session.flush()
            await self._touch(session, section.route_id)
            await session.commit()
            return model.id

    async def _step_route(self, session: AsyncSession, step_id: UUID) -> UUID:
        return await session.scalar(
            select(TrainingSectionModel.route_id)
            .join(TrainingStepModel, TrainingStepModel.section_id == TrainingSectionModel.id)
            .where(TrainingStepModel.id == step_id)
        )

    async def update_step(self, step_id: UUID, fields: StepFields) -> None:
        """Replace a step's editable fields.

        Args:
            step_id (UUID): The step.
            fields (StepFields): Kind, title, description and target.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            model = await session.get(TrainingStepModel, step_id)
            model.kind = fields.kind
            model.title = fields.title
            model.description = fields.description
            model.document_id = fields.document_id
            model.url = fields.url
            await self._touch(session, await self._step_route(session, step_id))
            await session.commit()

    async def delete_step(self, step_id: UUID) -> None:
        """Delete a step with its quiz.

        Args:
            step_id (UUID): The step.

        Returns:
            None

        Raises:
            ConflictError: When it has attendance.
        """

        async with self.database.session_factory() as session:
            section_id = await session.scalar(
                select(TrainingStepModel.section_id).where(TrainingStepModel.id == step_id)
            )
            route_id = await self._step_route(session, step_id)
            try:
                await session.execute(
                    delete(TrainingStepModel).where(TrainingStepModel.id == step_id)
                )
                ids = (
                    await session.scalars(
                        select(TrainingStepModel.id)
                        .where(TrainingStepModel.section_id == section_id)
                        .order_by(TrainingStepModel.position, TrainingStepModel.created_at)
                    )
                ).all()
                for position, other in enumerate(ids, start=1):
                    await session.execute(
                        update(TrainingStepModel)
                        .where(TrainingStepModel.id == other)
                        .values(position=position)
                    )
                await self._touch(session, route_id)
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("Alguien ya confirmó asistencia a este paso") from exc

    async def order_steps(self, section_id: UUID, step_ids: Sequence[UUID]) -> None:
        """Number the steps of a section in this order.

        Args:
            section_id (UUID): The section.
            step_ids (Sequence[UUID]): Every step of the section, in the new order.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            section = await session.get(TrainingSectionModel, section_id)
            for position, step_id in enumerate(step_ids, start=1):
                await session.execute(
                    update(TrainingStepModel)
                    .where(
                        TrainingStepModel.id == step_id,
                        TrainingStepModel.section_id == section_id,
                    )
                    .values(position=position)
                )
            await self._touch(session, section.route_id)
            await session.commit()

    async def replace_quiz(
        self, step_id: UUID, passing_score: int | None, questions: Sequence[QuizQuestion]
    ) -> None:
        """Replace the whole quiz of a step; earlier attempts stay.

        Args:
            step_id (UUID): The step.
            passing_score (int | None): Lowest passing score; ``None`` without questions.
            questions (Sequence[QuizQuestion]): The questions, in order.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            model = await session.get(TrainingStepModel, step_id)
            model.passing_score = passing_score
            await session.execute(
                delete(TrainingQuestionModel).where(TrainingQuestionModel.step_id == step_id)
            )
            session.add_all(
                TrainingQuestionModel(
                    step_id=step_id,
                    position=position,
                    text=question.text,
                    options=list(question.options),
                    correct_index=question.correct_index,
                )
                for position, question in enumerate(questions, start=1)
            )
            await self._touch(session, await self._step_route(session, step_id))
            await session.commit()

    # --- Attendance and attempts ---

    async def attendance_counts(self, step_ids: Iterable[UUID]) -> dict[UUID, int]:
        """How many people confirmed attendance on each step.

        Args:
            step_ids (Iterable[UUID]): The steps.

        Returns:
            dict[UUID, int]: Step -> count; steps nobody attended are left out.
        """

        ids = list(step_ids)
        if not ids:
            return {}
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(TrainingAttendanceModel.step_id, func.count())
                .where(TrainingAttendanceModel.step_id.in_(ids))
                .group_by(TrainingAttendanceModel.step_id)
            )
            return {step_id: int(n) for step_id, n in rows.all()}

    async def attendance_of(self, user_id: UUID, step_ids: Iterable[UUID]) -> dict[UUID, datetime]:
        """When the user confirmed attendance on each of these steps.

        Args:
            user_id (UUID): The person.
            step_ids (Iterable[UUID]): The steps.

        Returns:
            dict[UUID, datetime]: Step -> attended at.
        """

        ids = list(step_ids)
        if not ids:
            return {}
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(TrainingAttendanceModel.step_id, TrainingAttendanceModel.attended_at).where(
                    TrainingAttendanceModel.user_id == user_id,
                    TrainingAttendanceModel.step_id.in_(ids),
                )
            )
            return {step_id: at for step_id, at in rows.all()}

    async def attempts_of(self, user_id: UUID, step_ids: Iterable[UUID]) -> list[Attempt]:
        """The user's attempts on these steps.

        Args:
            user_id (UUID): The person.
            step_ids (Iterable[UUID]): The steps.

        Returns:
            list[Attempt]: Newest first.
        """

        ids = list(step_ids)
        if not ids:
            return []
        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(TrainingAttemptModel)
                .where(
                    TrainingAttemptModel.user_id == user_id,
                    TrainingAttemptModel.step_id.in_(ids),
                )
                .order_by(TrainingAttemptModel.created_at.desc(), TrainingAttemptModel.id)
            )
            return [_attempt(m) for m in models]

    async def confirm_attendance(self, user_id: UUID, step_id: UUID) -> datetime:
        """Record attendance once.

        Args:
            user_id (UUID): The person.
            step_id (UUID): The step.

        Returns:
            datetime: When attendance was first confirmed (a repeat keeps it).
        """

        async with self.database.session_factory() as session:
            await session.execute(
                insert(TrainingAttendanceModel)
                .values(user_id=user_id, step_id=step_id)
                .on_conflict_do_nothing(constraint="uq_training_attendance_user_step")
            )
            attended_at = await session.scalar(
                select(TrainingAttendanceModel.attended_at).where(
                    TrainingAttendanceModel.user_id == user_id,
                    TrainingAttendanceModel.step_id == step_id,
                )
            )
            await session.commit()
            return attended_at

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
        """Store a graded attempt.

        Args:
            user_id (UUID): The person.
            step_id (UUID): The step.
            answers (Sequence[int]): The chosen options.
            score (int): Score from 0 to 100.
            passed (bool): Whether it passes.
            correct_count (int): Right answers.
            total (int): Questions.

        Returns:
            Attempt: The stored attempt.
        """

        model = TrainingAttemptModel(
            user_id=user_id,
            step_id=step_id,
            answers=list(answers),
            score=score,
            passed=passed,
            correct_count=correct_count,
            total=total,
        )
        async with self.database.session_factory() as session:
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _attempt(model)

    async def step_attendance(self, step_ids: Iterable[UUID]) -> list[tuple[UUID, UUID, datetime]]:
        """Every attendance on these steps.

        Args:
            step_ids (Iterable[UUID]): The steps.

        Returns:
            list[tuple[UUID, UUID, datetime]]: User, step and when.
        """

        ids = list(step_ids)
        if not ids:
            return []
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(
                    TrainingAttendanceModel.user_id,
                    TrainingAttendanceModel.step_id,
                    TrainingAttendanceModel.attended_at,
                ).where(TrainingAttendanceModel.step_id.in_(ids))
            )
            return [(user_id, step_id, at) for user_id, step_id, at in rows.all()]

    async def step_attempts(self, step_ids: Iterable[UUID]) -> list[Attempt]:
        """Every attempt on these steps.

        Args:
            step_ids (Iterable[UUID]): The steps.

        Returns:
            list[Attempt]: Oldest first.
        """

        ids = list(step_ids)
        if not ids:
            return []
        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(TrainingAttemptModel)
                .where(TrainingAttemptModel.step_id.in_(ids))
                .order_by(TrainingAttemptModel.created_at, TrainingAttemptModel.id)
            )
            return [_attempt(m) for m in models]

    # --- Direct assignments ---

    async def routes_assigned_to(self, user_id: UUID) -> set[UUID]:
        """The routes assigned to the user directly.

        Args:
            user_id (UUID): The person.

        Returns:
            set[UUID]: Route identifiers.
        """

        async with self.database.session_factory() as session:
            ids = await session.scalars(
                select(TrainingRouteUserModel.route_id).where(
                    TrainingRouteUserModel.user_id == user_id
                )
            )
            return set(ids)

    async def assignments(self, route_id: UUID) -> list[Assignment]:
        """The people a route is assigned to directly.

        Args:
            route_id (UUID): The route.

        Returns:
            list[Assignment]: Oldest first.
        """

        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(TrainingRouteUserModel)
                .where(TrainingRouteUserModel.route_id == route_id)
                .order_by(TrainingRouteUserModel.assigned_at, TrainingRouteUserModel.id)
            )
            return [Assignment(m.route_id, m.user_id, m.assigned_by, m.assigned_at) for m in models]

    async def assignment_counts(self, route_ids: Iterable[UUID]) -> dict[UUID, int]:
        """How many people each route is assigned to directly.

        Args:
            route_ids (Iterable[UUID]): The routes.

        Returns:
            dict[UUID, int]: Route -> count; routes without assignments are left out.
        """

        ids = list(route_ids)
        if not ids:
            return {}
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(TrainingRouteUserModel.route_id, func.count())
                .where(TrainingRouteUserModel.route_id.in_(ids))
                .group_by(TrainingRouteUserModel.route_id)
            )
            return {route_id: int(n) for route_id, n in rows.all()}

    async def assign(self, route_id: UUID, user_ids: Sequence[UUID], assigned_by: str) -> None:
        """Assign the route to these people; someone already assigned keeps their assignment.

        Args:
            route_id (UUID): The route.
            user_ids (Sequence[UUID]): The people.
            assigned_by (str): Email of whoever assigns.

        Returns:
            None
        """

        ids = list(dict.fromkeys(user_ids))
        if not ids:
            return
        async with self.database.session_factory() as session:
            await session.execute(
                insert(TrainingRouteUserModel)
                .values(
                    [
                        {
                            "id": uuid.uuid4(),
                            "route_id": route_id,
                            "user_id": user_id,
                            "assigned_by": assigned_by,
                        }
                        for user_id in ids
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_training_route_users_route_user")
            )
            await self._touch(session, route_id)
            await session.commit()

    async def unassign(self, route_id: UUID, user_id: UUID) -> None:
        """Remove a direct assignment; attendance and attempts stay.

        Args:
            route_id (UUID): The route.
            user_id (UUID): The person.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            await session.execute(
                delete(TrainingRouteUserModel).where(
                    TrainingRouteUserModel.route_id == route_id,
                    TrainingRouteUserModel.user_id == user_id,
                )
            )
            await self._touch(session, route_id)
            await session.commit()
