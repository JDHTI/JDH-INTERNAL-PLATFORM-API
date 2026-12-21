"""Classifications of platform users and the salespeople delegated to them (2026-12-21).

A person classified as Supernumerario, Reemplazo, Asesora de call center (or any other
classification BI or Comercial creates) works on customers that are not theirs:

- the classification's ``access_level`` ``all`` gives every customer, **only in the quoter**;
- ``assigned`` gives the customers of the salespeople delegated to the person;
- a delegated salesperson has a first and a last day (both included, Bogotá's calendar). Any
  classification in force takes delegations: with ``all`` they count in the list updates.

Everything is decided on each request: access ends the day after ``valid_until`` or as soon as
the delegation or the classification is ended. Nothing is deleted.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

BOGOTA = ZoneInfo("America/Bogota")

ALL = "all"
ASSIGNED = "assigned"
ACCESS_LEVELS = (ALL, ASSIGNED)

# A person's classification.
IN_FORCE = "vigente"
EXPIRED = "vencido"
CLASSIFIED_STATUSES = (IN_FORCE, EXPIRED)
# The filter of the people: in force, expired or both.
EVERY = "todos"

# A delegation.
DELEGATION_IN_FORCE = "vigente"
SCHEDULED = "programada"
DELEGATION_EXPIRED = "vencida"
ENDED = "terminada"

MAX_SELLERS_PER_REQUEST = 50

# The permissions log (``permission_events``).
CLASSIFICATION_CREATED = "classification_created"
CLASSIFICATION_UPDATED = "classification_updated"
USER_CLASSIFIED = "user_classified"
USER_CLASSIFICATION_ENDED = "user_classification_ended"
SELLER_DELEGATED = "seller_delegated"
SELLER_DELEGATION_CHANGED = "seller_delegation_changed"
SELLER_DELEGATION_ENDED = "seller_delegation_ended"
EVENT_ACTIONS = (
    CLASSIFICATION_CREATED,
    CLASSIFICATION_UPDATED,
    USER_CLASSIFIED,
    USER_CLASSIFICATION_ENDED,
    SELLER_DELEGATED,
    SELLER_DELEGATION_CHANGED,
    SELLER_DELEGATION_ENDED,
)


@dataclass(frozen=True)
class Classification:
    """A classification of the catalog; ``user_count`` is its people in force."""

    id: UUID
    key: str
    name: str
    description: str | None
    access_level: str
    is_active: bool
    created_by_id: UUID | None
    created_at: datetime
    updated_by_id: UUID | None
    updated_at: datetime
    user_count: int = 0


@dataclass(frozen=True)
class ClassifiedUser:
    """A person's classification, from ``valid_from`` to ``valid_until`` (``None``: no end).

    Closing it (``ended_at``) keeps the row as history.
    """

    id: UUID
    user_id: UUID
    classification_id: UUID
    valid_from: date
    valid_until: date | None
    note: str | None
    created_by_id: UUID | None
    created_at: datetime
    ended_at: datetime | None = None
    ended_by_id: UUID | None = None

    @property
    def is_open(self) -> bool:
        """Not closed (it may still start later or have run out)."""

        return self.ended_at is None

    def in_force(self, today: date) -> bool:
        """Whether it gives access today."""

        return (
            self.ended_at is None
            and self.valid_from <= today
            and (self.valid_until is None or today <= self.valid_until)
        )

    def status(self, today: date) -> str:
        """``vigente`` while open and not run out (one starting later included), else
        ``vencido``."""

        if self.ended_at is None and (self.valid_until is None or today <= self.valid_until):
            return IN_FORCE
        return EXPIRED


@dataclass(frozen=True)
class SellerDelegation:
    """A salesperson delegated to a person, ``valid_from`` to ``valid_until`` included."""

    id: UUID
    user_id: UUID
    seller_code: str
    valid_from: date
    valid_until: date
    reason: str | None
    created_by_id: UUID | None
    created_at: datetime
    ended_at: datetime | None = None
    ended_by_id: UUID | None = None

    def in_force(self, today: date) -> bool:
        """Whether it gives the salesperson's customers today."""

        return self.ended_at is None and self.valid_from <= today <= self.valid_until

    def status(self, today: date) -> str:
        """``terminada`` (ended by hand), ``programada`` (starts later), ``vencida`` (ran
        out) or ``vigente``."""

        if self.ended_at is not None:
            return ENDED
        if today < self.valid_from:
            return SCHEDULED
        if today > self.valid_until:
            return DELEGATION_EXPIRED
        return DELEGATION_IN_FORCE

    def overlaps(self, start: date, end: date) -> bool:
        """Whether an open delegation shares a day with ``start``..``end``."""

        return self.ended_at is None and self.valid_from <= end and start <= self.valid_until

    @property
    def last_day(self) -> date:
        """The last day it gave access: the day it was ended (Bogotá), or ``valid_until``."""

        if self.ended_at is not None:
            return min(self.ended_at.astimezone(BOGOTA).date(), self.valid_until)
        return self.valid_until


def classification_key(name: str) -> str:
    """The kebab-case key of a classification's name, without accents."""

    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:50]
