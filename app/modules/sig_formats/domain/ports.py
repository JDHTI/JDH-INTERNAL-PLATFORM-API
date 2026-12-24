"""Contracts the SIG formats use cases need."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.sig_formats.domain.definition import Definition
from app.modules.sig_formats.domain.entities import (
    Format,
    FormatActivity,
    Inspection,
    InspectionFile,
    InspectionImport,
)


@dataclass(frozen=True)
class InspectionFilters:
    """Criteria of an inspections list; every one is optional."""

    format_id: UUID | None = None
    # Only these formats (the ones the caller sees); ``None`` is every format.
    format_ids: tuple[UUID, ...] | None = None
    date_from: date | None = None
    date_to: date | None = None
    site: str | None = None
    text: str | None = None
    source: str | None = None
    include_void: bool = False
    only_with_findings: bool = False


@dataclass(frozen=True)
class StoredFile:
    """A file the document manager keeps."""

    id: UUID
    name: str


@dataclass(frozen=True)
class FileLink:
    url: str
    filename: str
    expires_in: int


@dataclass(frozen=True)
class ParsedInspection:
    """An inspection read from a workbook, before it is checked and stored."""

    sheet: str
    label: str
    inspected_on: date | None
    inspector_name: str | None
    header: dict
    sections: dict
    observations: str | None = None
    # Days from the first day of its sheet, to date it from the fallback date when the sheet
    # does not say its week.
    day_offset: int = 0


@dataclass(frozen=True)
class ParsedWorkbook:
    inspections: tuple[ParsedInspection, ...]
    issues: tuple[str, ...]
    source_version: str | None = None


class Permissions(Protocol):
    """A module permission, area by area (``PermissionPolicy``)."""

    async def area_slugs(self, principal: Principal, action: str) -> frozenset[str] | None:
        """The areas where the caller holds ``action``; ``None`` is every area."""
        ...


class FormatRepository(Protocol):
    """Persistence of formats, inspections, their files and the imports."""

    async def list_formats(self, include_inactive: bool = False) -> list[Format]:
        """Every format with its current version, ordered for the menu.

        Args:
            include_inactive (bool): Also the formats taken out of use.

        Returns:
            list[Format]: The formats.
        """
        ...

    async def get_format(self, slug_or_code: str) -> Format | None:
        """A format by its slug (``extintores``) or code (``P.26.F.01``), with every version.

        Args:
            slug_or_code (str): Slug or code, any case.

        Returns:
            Format | None: The format.
        """
        ...

    async def owner_areas(self) -> frozenset[str]:
        """The areas that have formats of their own.

        Returns:
            frozenset[str]: Area slugs.
        """
        ...

    async def activity(self) -> dict[UUID, FormatActivity]:
        """How many valid inspections each format has and its latest date.

        Returns:
            dict[UUID, FormatActivity]: By format id.
        """
        ...

    async def set_template(self, version_id: UUID, document_id: UUID, filename: str) -> None:
        """Point a version at its original workbook in the document manager.

        Args:
            version_id (UUID): The version.
            document_id (UUID): The document.
            filename (str): Its file name.

        Returns:
            None
        """
        ...

    async def add_inspections(
        self, inspections: Sequence[Inspection], batch: InspectionImport | None = None
    ) -> list[Inspection]:
        """Store inspections, numbering each one per format, all or none.

        Args:
            inspections (Sequence[Inspection]): New inspections.
            batch (InspectionImport | None): The import they come from, stored with them.

        Returns:
            list[Inspection]: The stored inspections with their numbers.
        """
        ...

    async def get_inspection(self, inspection_id: UUID) -> Inspection | None:
        """An inspection with its files.

        Args:
            inspection_id (UUID): The inspection.

        Returns:
            Inspection | None: The inspection.
        """
        ...

    async def list_inspections(
        self, filters: InspectionFilters, page: int, size: int
    ) -> tuple[list[Inspection], int]:
        """A page of inspections, latest inspected first.

        Args:
            filters (InspectionFilters): Criteria.
            page (int): 1-based page.
            size (int): Page size.

        Returns:
            tuple[list[Inspection], int]: The page and the total.
        """
        ...

    async def every_inspection(self, filters: InspectionFilters) -> list[Inspection]:
        """Every inspection that matches, without its files, earliest first (an indicator).

        Args:
            filters (InspectionFilters): Criteria.

        Returns:
            list[Inspection]: The inspections.
        """
        ...

    async def void_inspection(self, inspection: Inspection) -> None:
        """Persist the void of an inspection (its ``voided_*`` fields).

        Args:
            inspection (Inspection): The inspection, already voided.

        Returns:
            None
        """
        ...

    async def add_file(self, inspection_id: UUID, file: InspectionFile) -> None:
        """Link a document to an inspection.

        Args:
            inspection_id (UUID): The inspection.
            file (InspectionFile): The file.

        Returns:
            None
        """
        ...

    async def remove_file(self, inspection_id: UUID, document_id: UUID) -> None:
        """Unlink a document from an inspection.

        Args:
            inspection_id (UUID): The inspection.
            document_id (UUID): The document.

        Returns:
            None
        """
        ...

    async def import_exists(self, format_id: UUID, checksum: str) -> bool:
        """Whether a workbook with this checksum was already imported into the format.

        Args:
            format_id (UUID): The format.
            checksum (str): SHA-256 of the workbook.

        Returns:
            bool: ``True`` when it was.
        """
        ...

    async def list_imports(self, format_id: UUID, limit: int = 50) -> list[InspectionImport]:
        """The latest imports of a format.

        Args:
            format_id (UUID): The format.
            limit (int): How many.

        Returns:
            list[InspectionImport]: Newest first.
        """
        ...


class FileStore(Protocol):
    """The document manager of each format's area: one folder per format."""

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
        """Upload a file to the folder of the format.

        Returns:
            StoredFile: The stored document.
        """
        ...

    async def read(self, principal: Principal, document_id: UUID) -> bytes:
        """The bytes of a document.

        Returns:
            bytes: Its content.
        """
        ...

    async def link(self, principal: Principal, document_id: UUID, *, inline: bool) -> FileLink:
        """A temporary link to a document.

        Returns:
            FileLink: The signed link.
        """
        ...

    async def discard(self, principal: Principal, document_id: UUID) -> None:
        """Delete a document this module stored.

        Returns:
            None
        """
        ...


class WorkbookCodec(Protocol):
    """Reads and writes the original Excel of a format (its binding to the SIG sheet)."""

    def supports(self, code: str) -> bool:
        """Whether there is a binding for the format."""
        ...

    def read(self, code: str, definition: Definition, content: bytes) -> ParsedWorkbook:
        """Read every inspection a historical workbook holds.

        Args:
            code (str): The format code.
            definition (Definition): The version the inspections are read into.
            content (bytes): The ``.xlsx``.

        Returns:
            ParsedWorkbook: The inspections and what could not be read.
        """
        ...

    def write(
        self, code: str, definition: Definition, inspection: Inspection, template: bytes
    ) -> bytes:
        """Fill the original sheet with an inspection.

        Args:
            code (str): The format code.
            definition (Definition): The inspection's version.
            inspection (Inspection): The inspection.
            template (bytes): The original ``.xlsx``.

        Returns:
            bytes: The filled ``.xlsx``.
        """
        ...

    def bundled_template(self, code: str, version: str) -> bytes | None:
        """The original workbook shipped with the API for a version, if any."""
        ...


class SiteDirectory(Protocol):
    """The company's sites, offered as the «sede» of an inspection."""

    async def names(self) -> list[str]:
        """Active site names, sorted."""
        ...
