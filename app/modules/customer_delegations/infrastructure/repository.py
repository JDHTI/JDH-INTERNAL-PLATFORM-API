"""PostgreSQL store of the classifications and the delegated salespeople."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update

from app.core.errors import NotFoundError
from app.infrastructure.database import Database
from app.modules.customer_delegations.domain.entities import (
    Classification,
    ClassifiedUser,
    SellerDelegation,
)
from app.modules.customer_delegations.infrastructure.models import (
    ClassificationModel as C,
)
from app.modules.customer_delegations.infrastructure.models import (
    ClassifiedUserModel as U,
)
from app.modules.customer_delegations.infrastructure.models import (
    SellerDelegationModel as D,
)


def _classification(model: C, user_count: int = 0) -> Classification:
    return Classification(
        id=model.id,
        key=model.key,
        name=model.name,
        description=model.description,
        access_level=model.access_level,
        is_active=model.is_active,
        created_by_id=model.created_by_id,
        created_at=model.created_at,
        updated_by_id=model.updated_by_id,
        updated_at=model.updated_at,
        user_count=user_count,
    )


def _classified(model: U) -> ClassifiedUser:
    return ClassifiedUser(
        id=model.id,
        user_id=model.user_id,
        classification_id=model.classification_id,
        valid_from=model.valid_from,
        valid_until=model.valid_until,
        note=model.note,
        created_by_id=model.created_by_id,
        created_at=model.created_at,
        ended_at=model.ended_at,
        ended_by_id=model.ended_by_id,
    )


def _delegation(model: D) -> SellerDelegation:
    return SellerDelegation(
        id=model.id,
        user_id=model.user_id,
        seller_code=model.seller_code,
        valid_from=model.valid_from,
        valid_until=model.valid_until,
        reason=model.reason,
        created_by_id=model.created_by_id,
        created_at=model.created_at,
        ended_at=model.ended_at,
        ended_by_id=model.ended_by_id,
    )


class SqlAlchemyDelegationRepository:
    """Classifications, classified people and delegations (``0137``)."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Application database.
        """

        self.database = database

    # --- Classifications ---

    async def list_classifications(
        self, include_inactive: bool, today: date
    ) -> list[Classification]:
        """The catalog by name with its people in force.

        Args:
            include_inactive (bool): Also the deactivated ones.
            today (date): The day that decides who is in force.

        Returns:
            list[Classification]: The classifications.
        """

        in_force = (
            select(U.classification_id, func.count().label("people"))
            .where(
                U.ended_at.is_(None),
                U.valid_from <= today,
                or_(U.valid_until.is_(None), U.valid_until >= today),
            )
            .group_by(U.classification_id)
            .subquery()
        )
        statement = (
            select(C, func.coalesce(in_force.c.people, 0))
            .outerjoin(in_force, in_force.c.classification_id == C.id)
            .order_by(C.name)
        )
        if not include_inactive:
            statement = statement.where(C.is_active.is_(True))
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [_classification(model, int(people)) for model, people in rows]

    async def get_classification(self, classification_id: UUID) -> Classification | None:
        """One classification by id."""

        async with self.database.session_factory() as session:
            model = await session.get(C, classification_id)
            return _classification(model) if model else None

    async def classification_taken(
        self, name: str, key: str | None, exclude_id: UUID | None = None
    ) -> bool:
        """Whether another classification has this name (any case) or key (when given)."""

        same_name = func.lower(C.name) == name.strip().lower()
        statement = select(C.id).where(or_(same_name, C.key == key) if key else same_name)
        if exclude_id is not None:
            statement = statement.where(C.id != exclude_id)
        async with self.database.session_factory() as session:
            return (await session.scalar(statement.limit(1))) is not None

    async def create_classification(
        self,
        *,
        key: str,
        name: str,
        description: str | None,
        access_level: str,
        actor_id: UUID | None,
    ) -> Classification:
        """Store a new active classification."""

        model = C(
            key=key,
            name=name,
            description=description,
            access_level=access_level,
            is_active=True,
            created_by_id=actor_id,
            updated_by_id=actor_id,
        )
        async with self.database.session_factory() as session:
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _classification(model)

    async def update_classification(
        self,
        classification_id: UUID,
        *,
        name: str,
        description: str | None,
        is_active: bool,
        actor_id: UUID | None,
    ) -> Classification:
        """Change a classification (its level never changes)."""

        async with self.database.session_factory() as session:
            model = await session.get(C, classification_id)
            if model is None:
                raise NotFoundError("Clasificación no encontrada")
            model.name = name
            model.description = description
            model.is_active = is_active
            model.updated_by_id = actor_id
            model.updated_at = func.now()
            await session.commit()
            await session.refresh(model)
            return _classification(model)

    # --- Classified people ---

    async def open_classification(self, user_id: UUID) -> ClassifiedUser | None:
        """The person's classification that is not closed."""

        async with self.database.session_factory() as session:
            model = await session.scalar(
                select(U).where(U.user_id == user_id, U.ended_at.is_(None))
            )
            return _classified(model) if model else None

    async def classified(self) -> list[ClassifiedUser]:
        """Every classification of every person, newest first."""

        async with self.database.session_factory() as session:
            rows = await session.scalars(select(U).order_by(U.created_at.desc(), U.id))
            return [_classified(row) for row in rows]

    async def create_classified(
        self,
        *,
        user_id: UUID,
        classification_id: UUID,
        valid_from: date,
        valid_until: date | None,
        note: str | None,
        actor_id: UUID | None,
    ) -> ClassifiedUser:
        """Classify a person."""

        model = U(
            user_id=user_id,
            classification_id=classification_id,
            valid_from=valid_from,
            valid_until=valid_until,
            note=note,
            created_by_id=actor_id,
        )
        async with self.database.session_factory() as session:
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _classified(model)

    async def update_classified(
        self,
        classified_id: UUID,
        *,
        classification_id: UUID,
        valid_from: date,
        valid_until: date | None,
        note: str | None,
    ) -> ClassifiedUser:
        """Change an open classification."""

        async with self.database.session_factory() as session:
            model = await session.get(U, classified_id)
            if model is None:
                raise NotFoundError("La persona no está clasificada")
            model.classification_id = classification_id
            model.valid_from = valid_from
            model.valid_until = valid_until
            model.note = note
            await session.commit()
            await session.refresh(model)
            return _classified(model)

    async def end_classified(
        self, classified_id: UUID, *, at: datetime, actor_id: UUID | None
    ) -> ClassifiedUser:
        """Close a classification."""

        async with self.database.session_factory() as session:
            model = await session.get(U, classified_id)
            if model is None:
                raise NotFoundError("La persona no está clasificada")
            model.ended_at = at
            model.ended_by_id = actor_id
            await session.commit()
            await session.refresh(model)
            return _classified(model)

    # --- Delegations ---

    async def delegations(
        self, user_ids: Iterable[UUID] | None = None, *, include_ended: bool = True
    ) -> list[SellerDelegation]:
        """The delegations of these people (``None``: everyone's), newest first."""

        statement = select(D).order_by(D.valid_from.desc(), D.created_at.desc(), D.id)
        if user_ids is not None:
            ids = list(user_ids)
            if not ids:
                return []
            statement = statement.where(D.user_id.in_(ids))
        if not include_ended:
            statement = statement.where(D.ended_at.is_(None))
        async with self.database.session_factory() as session:
            return [_delegation(row) for row in await session.scalars(statement)]

    async def delegations_of_codes(self, codes: Sequence[str]) -> list[SellerDelegation]:
        """The open delegations of these salesperson codes."""

        if not codes:
            return []
        async with self.database.session_factory() as session:
            rows = await session.scalars(
                select(D).where(D.seller_code.in_(list(codes)), D.ended_at.is_(None))
            )
            return [_delegation(row) for row in rows]

    async def get_delegation(self, delegation_id: UUID) -> SellerDelegation | None:
        """One delegation by id."""

        async with self.database.session_factory() as session:
            model = await session.get(D, delegation_id)
            return _delegation(model) if model else None

    async def create_delegations(
        self,
        user_id: UUID,
        codes: Sequence[str],
        *,
        valid_from: date,
        valid_until: date,
        reason: str | None,
        actor_id: UUID | None,
    ) -> list[SellerDelegation]:
        """Delegate these salespeople to the person, in one transaction."""

        models = [
            D(
                user_id=user_id,
                seller_code=code,
                valid_from=valid_from,
                valid_until=valid_until,
                reason=reason,
                created_by_id=actor_id,
            )
            for code in codes
        ]
        async with self.database.session_factory() as session:
            session.add_all(models)
            await session.commit()
            for model in models:
                await session.refresh(model)
            return [_delegation(model) for model in models]

    async def update_delegation(
        self, delegation_id: UUID, *, valid_until: date, reason: str | None
    ) -> SellerDelegation:
        """Change a delegation's last day or reason."""

        async with self.database.session_factory() as session:
            model = await session.get(D, delegation_id)
            if model is None:
                raise NotFoundError("Delegación no encontrada")
            model.valid_until = valid_until
            model.reason = reason
            await session.commit()
            await session.refresh(model)
            return _delegation(model)

    async def end_delegations(
        self, delegation_ids: Sequence[UUID], *, at: datetime, actor_id: UUID | None
    ) -> list[SellerDelegation]:
        """End these delegations now (the ones already ended are left alone)."""

        if not delegation_ids:
            return []
        async with self.database.session_factory() as session:
            rows = await session.scalars(
                update(D)
                .where(D.id.in_(list(delegation_ids)), D.ended_at.is_(None))
                .values(ended_at=at, ended_by_id=actor_id)
                .returning(D)
            )
            ended = [_delegation(row) for row in rows]
            await session.commit()
            return ended
