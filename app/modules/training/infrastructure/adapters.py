"""Adapters over the areas, documents, identity and directory modules."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from uuid import UUID

from app.core.errors import NotFoundError
from app.modules.areas.domain.ports import AreaRepository, UserDirectory
from app.modules.documents.application.dto import SearchQuery
from app.modules.documents.application.service import DocumentService
from app.modules.identity.domain.principal import Principal
from app.modules.training.domain.entities import Membership
from app.modules.training.domain.ports import (
    AreaInfo,
    DocumentRef,
    DocumentSearchPage,
    DownloadLink,
    Member,
    Person,
    RoleInfo,
)


class AreaRepositoryDirectory:
    """Areas, roles and memberships through the areas module's repository port."""

    def __init__(self, repository: AreaRepository) -> None:
        """Create the adapter.

        Args:
            repository (AreaRepository): The areas module's repository.
        """

        self.repository = repository

    async def areas(self) -> list[AreaInfo]:
        """Every area, in display order.

        Returns:
            list[AreaInfo]: The areas.
        """

        return [AreaInfo(a.id, a.slug, a.name) for a in await self.repository.list_areas()]

    async def area_by_slug(self, slug: str) -> AreaInfo | None:
        """The area with this slug.

        Args:
            slug (str): Area slug.

        Returns:
            AreaInfo | None: The area when it exists.
        """

        area = await self.repository.get_by_slug(slug)
        return AreaInfo(area.id, area.slug, area.name) if area else None

    async def roles(self) -> list[RoleInfo]:
        """Every role of every area.

        Returns:
            list[RoleInfo]: Roles by area, then name.
        """

        roles: list[RoleInfo] = []
        for area in await self.repository.list_areas():
            roles.extend(
                RoleInfo(r.id, r.area_id, r.name) for r in await self.repository.list_roles(area.id)
            )
        return roles

    async def memberships(self, user_id: UUID) -> list[Membership]:
        """The areas where the user is a member, with their role.

        Args:
            user_id (UUID): The user.

        Returns:
            list[Membership]: One per area; an area responsible without a role is left out.
        """

        return [
            Membership(area.id, role.id)
            for area, role in await self.repository.list_areas_for_user(user_id)
            if role is not None
        ]

    async def members(self, area_ids: Iterable[UUID]) -> list[Member]:
        """The members of these areas.

        Args:
            area_ids (Iterable[UUID]): The areas.

        Returns:
            list[Member]: Each membership with its role.
        """

        members: list[Member] = []
        for area_id in dict.fromkeys(area_ids):
            members.extend(
                Member(m.user_id, m.area_id, m.role_id)
                for m in await self.repository.list_members(area_id)
            )
        return members


class DocumentManagerFiles:
    """Documents of the Documentos module for a training step.

    The document service given here must not check the ``documentos`` permission
    (``UnrestrictedAreaAccess``): the training service has already checked that the step is
    assigned and unlocked, or that the caller manages the route.
    """

    def __init__(self, documents: DocumentService) -> None:
        """Create the adapter.

        Args:
            documents (DocumentService): Document service without area checks.
        """

        self.documents = documents

    async def get(self, document_id: UUID, principal: Principal) -> DocumentRef | None:
        """The document, or ``None`` when it does not exist.

        Args:
            document_id (UUID): The document.
            principal (Principal): The caller.

        Returns:
            DocumentRef | None: Its name, extension, size and area.
        """

        try:
            document = await self.documents.get_document(document_id, principal)
        except NotFoundError:
            return None
        return DocumentRef(
            id=document.id,
            area_id=document.area_id,
            name=document.name,
            extension=document.extension,
            size_bytes=document.size_bytes,
        )

    async def download_link(self, document_id: UUID, principal: Principal) -> DownloadLink:
        """The same signed link as ``/documents/{id}/download-url``.

        Args:
            document_id (UUID): The document.
            principal (Principal): The caller.

        Returns:
            DownloadLink: URL, file name and validity in seconds.
        """

        link = await self.documents.download_link(document_id, principal)
        return DownloadLink(url=link.url, filename=link.filename, expires_in=link.expires_in)

    async def search(
        self, area_slug: str, text: str | None, page: int, size: int, principal: Principal
    ) -> DocumentSearchPage:
        """The documents of one area, as ``/documents/search`` pages them.

        Args:
            area_slug (str): The area whose repository is searched.
            text (str | None): Text in the name, file name or description.
            page (int): 1-based page.
            size (int): Page size, up to 100.
            principal (Principal): The caller.

        Returns:
            DocumentSearchPage: The documents, newest first.
        """

        found = await self.documents.search(
            SearchQuery(area_slug=area_slug, text=text, page=page, size=size), principal
        )
        return DocumentSearchPage(
            items=list(found.items),
            total=found.total,
            page=found.page,
            size=found.size,
            pages=found.pages,
        )


class PlatformPeople:
    """Users from the identity module and their hire date from the employee directory."""

    def __init__(self, users: UserDirectory, directory) -> None:
        """Create the adapter.

        Args:
            users (UserDirectory): The identity module's user lookups.
            directory (DirectoryService): The employee directory.
        """

        self.users = users
        self.directory = directory

    async def get_users(self, user_ids: Iterable[UUID]) -> dict[UUID, Person]:
        """Several users at once.

        Args:
            user_ids (Iterable[UUID]): The users.

        Returns:
            dict[UUID, Person]: Found users by identifier.
        """

        found = await self.users.get_users(list(user_ids))
        return {
            user_id: Person(user.id, user.email, user.display_name, user.is_active)
            for user_id, user in found.items()
        }

    async def hire_dates(self, user_ids: list[UUID]) -> dict[UUID, date | None]:
        """The hire date of the employee of each user.

        Args:
            user_ids (list[UUID]): The users.

        Returns:
            dict[UUID, date | None]: Users with an employee and their hire date.
        """

        return await self.directory.hire_dates_of_users(user_ids)

    async def search(self, query: str, limit: int) -> list[Person]:
        """Active users whose name or email contains the text.

        Args:
            query (str): Text to look for.
            limit (int): Most users to return.

        Returns:
            list[Person]: Matching active users by name.
        """

        return [
            Person(u.id, u.email, u.display_name, u.is_active)
            for u in await self.users.search_users(query, limit)
        ]
