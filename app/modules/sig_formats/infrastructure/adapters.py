"""The document manager and the sites, as the SIG formats use them.

Every file of a format (its original sheet, the supports of its inspections, the historical
workbooks) lives in the document manager of the formats' area (SST), in one folder per format
named after its code («P.26.F.01 Inspección extintores»), created the first time. The document
service this store receives does not check area membership: whoever registers an inspection
from another area (an operator filling the forklift check) files its support there, after the
module's own permission check.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID, uuid4

from app.core.errors import ConflictError, InvalidInputError
from app.modules.documents.application.dto import UploadCommand
from app.modules.documents.application.service import DocumentService
from app.modules.identity.domain.principal import Principal
from app.modules.sig_formats.domain.entities import Format
from app.modules.sig_formats.domain.ports import FileLink, StoredFile
from app.modules.sites.application.service import SiteService


class ObjectReader(Protocol):
    """Reads the bytes of an object of the bucket (``S3Storage``)."""

    async def get_object(self, key: str) -> bytes: ...


class DocumentManagerFormatFiles:
    """Files of the formats in a folder per format of the document manager."""

    def __init__(
        self, documents: DocumentService, storage: ObjectReader, area_slug: str | None
    ) -> None:
        """Create the store.

        Args:
            documents (DocumentService): Document service without the area membership check.
            storage (ObjectStorage): Where the bytes are, to read an original sheet.
            area_slug (str | None): The formats' area (``SIG_FORMATS_AREA_SLUG``).
        """

        self.documents = documents
        self.storage = storage
        self.area_slug = (area_slug or "").strip() or None

    def _area(self) -> str:
        if self.area_slug is None:
            raise InvalidInputError(
                "No hay un área configurada para los formatos (SIG_FORMATS_AREA_SLUG)"
            )
        return self.area_slug

    @staticmethod
    def folder_name(fmt: Format) -> str:
        return f"{fmt.code} {fmt.name}"[:150]

    async def _folder_id(self, principal: Principal, fmt: Format) -> UUID:
        area, name = self._area(), self.folder_name(fmt)

        async def existing() -> UUID | None:
            for view in await self.documents.list_folders(area, principal):
                if view.folder.name.lower() == name.lower():
                    return view.folder.id
            return None

        found = await existing()
        if found is not None:
            return found
        try:
            created = await self.documents.create_folder(
                area,
                name,
                f"Formato {fmt.code} del SIG: original, soportes e históricos",
                principal,
            )
        except ConflictError:  # created between the listing and now
            found = await existing()
            if found is None:
                raise
            return found
        return created.folder.id

    async def store(
        self,
        principal: Principal,
        fmt: Format,
        filename: str,
        content: bytes,
        *,
        name: str,
        description: str | None,
        tags: Sequence[str],
    ) -> StoredFile:
        folder_id = await self._folder_id(principal, fmt)
        for attempt in range(3):
            command = UploadCommand(
                filename=filename,
                content=content,
                name=name if attempt == 0 else f"{name} {uuid4().hex[:6]}",
                description=description,
                tags=",".join(tags),
            )
            try:
                document = await self.documents.upload(self._area(), folder_id, command, principal)
            except ConflictError:
                continue
            return StoredFile(id=document.id, name=document.name)
        raise ConflictError("No se pudo dar un nombre único al archivo; inténtalo de nuevo")

    async def read(self, principal: Principal, document_id: UUID) -> bytes:
        document = await self.documents.get_document(document_id, principal)
        return await self.storage.get_object(document.storage_key)

    async def link(self, principal: Principal, document_id: UUID, *, inline: bool) -> FileLink:
        link = await self.documents.download_link(document_id, principal, inline=inline)
        return FileLink(url=link.url, filename=link.filename, expires_in=link.expires_in)

    async def discard(self, principal: Principal, document_id: UUID) -> None:
        await self.documents.delete_document(document_id, principal)


class SiteCatalogDirectory:
    """The active sites of the sites catalog."""

    def __init__(self, sites: SiteService) -> None:
        """Create the directory.

        Args:
            sites (SiteService): The sites catalog.
        """

        self.sites = sites

    async def names(self) -> list[str]:
        return sorted(site.name for site in await self.sites.list_sites())


__all__ = ["DocumentManagerFormatFiles", "SiteCatalogDirectory"]
