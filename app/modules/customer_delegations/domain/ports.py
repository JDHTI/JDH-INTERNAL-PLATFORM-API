"""Ports of the customer delegations module."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from app.modules.customer_delegations.domain.entities import (
    Classification,
    ClassifiedUser,
    SellerDelegation,
)


class DelegationRepository(Protocol):
    """Classifications, classified people and delegated salespeople."""

    async def list_classifications(
        self, include_inactive: bool, today: date
    ) -> list[Classification]:
        """The catalog by name, each with its people in force (``user_count``)."""
        ...

    async def get_classification(self, classification_id: UUID) -> Classification | None:
        """One classification."""
        ...

    async def classification_taken(
        self, name: str, key: str | None, exclude_id: UUID | None = None
    ) -> bool:
        """Whether another classification has this name (any case) or key (when given)."""
        ...

    async def create_classification(
        self,
        *,
        key: str,
        name: str,
        description: str | None,
        access_level: str,
        actor_id: UUID | None,
    ) -> Classification:
        """Store a new classification."""
        ...

    async def update_classification(
        self,
        classification_id: UUID,
        *,
        name: str,
        description: str | None,
        is_active: bool,
        actor_id: UUID | None,
    ) -> Classification:
        """Change a classification's name, description or state."""
        ...

    async def open_classification(self, user_id: UUID) -> ClassifiedUser | None:
        """The person's classification that is not closed, if any."""
        ...

    async def classified(self) -> list[ClassifiedUser]:
        """Every classification of every person, closed ones included."""
        ...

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
        """Classify a person (no other open classification)."""
        ...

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
        ...

    async def end_classified(
        self, classified_id: UUID, *, at: datetime, actor_id: UUID | None
    ) -> ClassifiedUser:
        """Close a classification."""
        ...

    async def delegations(
        self, user_ids: Iterable[UUID] | None = None, *, include_ended: bool = True
    ) -> list[SellerDelegation]:
        """The delegations of these people (``None``: everyone's), newest first."""
        ...

    async def delegations_of_codes(self, codes: Sequence[str]) -> list[SellerDelegation]:
        """The open delegations of these salesperson codes."""
        ...

    async def get_delegation(self, delegation_id: UUID) -> SellerDelegation | None:
        """One delegation."""
        ...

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
        """Delegate these salespeople to the person, one row each."""
        ...

    async def update_delegation(
        self, delegation_id: UUID, *, valid_until: date, reason: str | None
    ) -> SellerDelegation:
        """Change a delegation's last day or reason."""
        ...

    async def end_delegations(
        self, delegation_ids: Sequence[UUID], *, at: datetime, actor_id: UUID | None
    ) -> list[SellerDelegation]:
        """End these delegations now."""
        ...


class DelegationLookup(Protocol):
    """What the sales scope reads of a person: their classification and delegations."""

    async def open_classification(self, user_id: UUID) -> ClassifiedUser | None: ...

    async def get_classification(self, classification_id: UUID) -> Classification | None: ...

    async def delegations(
        self, user_ids: Iterable[UUID] | None = None, *, include_ended: bool = True
    ) -> list[SellerDelegation]: ...
