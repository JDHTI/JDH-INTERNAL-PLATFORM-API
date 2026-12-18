"""The authenticated caller, as other modules see it."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

# The id of nobody: a viewed person without a platform user owns no record (never ``None``,
# which several "mine" filters read as "everyone").
NOBODY = UUID(int=0)

SELLER_VIEW = "seller"
COORDINATOR_VIEW = "coordinator"
DIRECTOR_VIEW = "director"
VIEW_KINDS = (SELLER_VIEW, COORDINATOR_VIEW, DIRECTOR_VIEW)


@dataclass(frozen=True)
class ViewSubject:
    """The person of the commercial master BI or an administrator is acting as (vista
    comercial, 2026-12-18): their permissions and customers apply, while every record keeps
    the real user as its author."""

    kind: str
    code: str
    name: str | None
    email: str | None
    # Their platform user, when they have one: their own areas and roles apply.
    user_id: UUID | None
    # Without a user: the role of Comercial their kind takes (Asesor comercial, Coordinador,
    # Director).
    role_name: str


@dataclass(frozen=True)
class Principal:
    """Who is performing the current request.

    Other modules (areas, documents) depend on this value instead of the
    identity persistence model, so they never read the users table.

    ``user_id``, ``email`` and ``display_name`` are always the real person, the author of
    whatever the request writes. Under a commercial view (``view``) the platform role is
    dropped (``is_platform_admin`` false, ``role`` user) and the permissions and customers
    are the viewed person's: read them through :attr:`access_user_id` and
    :attr:`identity_email`.
    """

    user_id: UUID
    # Email when Entra provides one, otherwise the display name: used to
    # attribute folders and documents to a person.
    email: str
    display_name: str | None
    # Holders of the platform ``owner`` or ``admin`` role manage every area.
    is_platform_admin: bool
    # Global role code: owner, admin, moderator or user.
    role: str = "user"
    view: ViewSubject | None = None

    @property
    def access_user_id(self) -> UUID:
        """Whose areas, roles and own records count: the viewed person's user, or nobody
        when they have none; the caller's otherwise."""

        if self.view is None:
            return self.user_id
        return self.view.user_id or NOBODY

    @property
    def identity_email(self) -> str:
        """The e-mail that says who the person is to the sales force (seller codes,
        coordinators, approvers): the viewed person's under a view."""

        if self.view is None:
            return self.email
        return self.view.email or ""

    @property
    def is_owner(self) -> bool:
        """Whether the caller is the platform owner."""

        return self.role == "owner"

    def viewing(self, subject: ViewSubject) -> Principal:
        """This caller acting as ``subject``: no platform role, the subject's access."""

        return Principal(
            user_id=self.user_id,
            email=self.email,
            display_name=self.display_name,
            is_platform_admin=False,
            role="user",
            view=subject,
        )

    @property
    def is_moderator(self) -> bool:
        """Whether the caller reads everything but writes nothing."""

        return self.role == "moderator"


@dataclass(frozen=True)
class DirectoryUser:
    """The fields of a platform user that other modules show."""

    id: UUID
    email: str | None
    display_name: str | None
    is_active: bool = True
