"""The access level of a person's classification in force."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from app.modules.customer_delegations.domain.entities import Classification
from app.modules.customer_delegations.domain.ports import DelegationLookup


async def in_force_level(
    lookup: DelegationLookup, user_id: UUID, today: date
) -> tuple[str | None, Classification | None]:
    """The access level of the person's classification in force, and the classification.

    In force: open, within its dates and with its catalog entry active (a deactivated
    classification stops giving access).

    Args:
        lookup (DelegationLookup): Classifications and delegations.
        user_id (UUID): The person.
        today (date): Bogotá's today.

    Returns:
        tuple: ``(access_level, classification)``; ``(None, None)`` without one in force.
    """

    classified = await lookup.open_classification(user_id)
    if classified is None or not classified.in_force(today):
        return None, None
    classification = await lookup.get_classification(classified.classification_id)
    if classification is None or not classification.is_active:
        return None, None
    return classification.access_level, classification
