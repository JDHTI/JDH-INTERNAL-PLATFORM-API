"""Formats of the SIG, their versions and the inspections filled with them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.modules.sig_formats.domain.definition import Definition

# Where an inspection comes from: filled in the intranet or read from a historical workbook.
SOURCE_APP = "app"
SOURCE_IMPORT = "importacion"
# What a file of an inspection is: a support (photo, signed sheet) or the workbook it came from.
FILE_SUPPORT = "soporte"
FILE_ORIGINAL = "original"


@dataclass(frozen=True)
class FormatVersion:
    """A version of a format as the SIG published it, with its form and its original sheet."""

    id: UUID
    format_id: UUID
    version: str
    issued_on: date
    definition: Definition
    is_current: bool
    # The original workbook in the document manager; ``None`` uses the one shipped with the API.
    template_document_id: UUID | None = None
    template_filename: str | None = None
    created_at: datetime | None = None


@dataclass(frozen=True)
class Format:
    """A SIG format (P.26.F.01) and where it sits: area, process, category and short name.

    An exclusive format is only seen from its own area; the others may also be filled from an
    area without formats of its own (an operator of Logística and SST's forklift check).
    """

    id: UUID
    code: str
    slug: str
    name: str
    short_name: str
    process_code: str
    process_name: str
    category: str
    category_label: str
    description: str | None
    icon: str | None
    sort_order: int
    is_active: bool
    area_slug: str
    is_exclusive: bool = False
    current: FormatVersion | None = None
    versions: tuple[FormatVersion, ...] = ()


@dataclass(frozen=True)
class FormatActivity:
    """How much a format is used: its inspections and the latest date inspected."""

    inspections: int = 0
    last_inspected_on: date | None = None


@dataclass(frozen=True)
class InspectionFile:
    """A file of an inspection, kept in the document manager."""

    document_id: UUID
    name: str
    kind: str
    uploaded_by: str
    created_at: datetime


@dataclass
class Inspection:
    """One filled inspection: who, when, with which version, and the answers."""

    id: UUID
    format_id: UUID
    format_code: str
    format_version_id: UUID
    version: str
    inspected_on: date
    inspector_name: str
    header: dict[str, Any]
    sections: dict[str, Any]
    ok_count: int
    bad_count: int
    na_count: int
    score: Decimal | None
    source: str
    registered_by_id: UUID | None
    registered_by_email: str
    registered_by_name: str | None
    registered_at: datetime
    site: str | None = None
    subject: str | None = None
    observations: str | None = None
    import_id: UUID | None = None
    # Number per format, given when it is stored (P.26.F.01-00012).
    number: int = 0
    voided_at: datetime | None = None
    voided_by: str | None = None
    void_reason: str | None = None
    files: list[InspectionFile] = field(default_factory=list)

    @property
    def consecutive(self) -> str:
        return f"{self.format_code}-{self.number:05d}"

    @property
    def is_void(self) -> bool:
        return self.voided_at is not None


@dataclass(frozen=True)
class InspectionImport:
    """A historical workbook read into inspections, kept in the document manager."""

    id: UUID
    format_id: UUID
    format_version_id: UUID
    filename: str
    document_id: UUID | None
    imported_by_email: str
    imported_by_name: str | None
    created_at: datetime
    created: int
    skipped: int
    issues: tuple[str, ...] = ()
    # The version printed in the workbook ("02"), when it says.
    source_version: str | None = None
    # SHA-256 of the workbook: the same file is never imported twice into a format.
    checksum: str | None = None
