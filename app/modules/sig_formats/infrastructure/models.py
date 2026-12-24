"""Tables of the SIG formats (migrations ``0114`` and ``0139``)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class SigFormatModel(Base):
    """A format of the SIG and where it sits in the menu."""

    __tablename__ = "sig_formats"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    short_name: Mapped[str] = mapped_column(String(80), nullable=False)
    process_code: Mapped[str] = mapped_column(String(20), nullable=False)
    process_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    category_label: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str | None] = mapped_column(String(64))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # The area that owns it (its menu and its document manager); an exclusive one is only seen
    # from there.
    area_slug: Mapped[str] = mapped_column(String(50), nullable=False)
    is_exclusive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SigFormatVersionModel(Base):
    """A published version of a format: its form (JSON) and its original workbook."""

    __tablename__ = "sig_format_versions"
    __table_args__ = (UniqueConstraint("format_id", "version", name="uq_sig_format_versions"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    format_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sig_formats.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(10), nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    template_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL")
    )
    template_filename: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SigInspectionImportModel(Base):
    """A historical workbook read into inspections."""

    __tablename__ = "sig_inspection_imports"
    __table_args__ = (
        UniqueConstraint("format_id", "checksum", name="uq_sig_inspection_imports_checksum"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    format_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sig_formats.id", ondelete="RESTRICT"), nullable=False
    )
    format_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sig_format_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL")
    )
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(30))
    created_count: Mapped[int] = mapped_column(Integer, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False)
    issues: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    imported_by_email: Mapped[str] = mapped_column(String(320), nullable=False)
    imported_by_name: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SigInspectionModel(Base):
    """A filled inspection, numbered per format; never edited, only voided."""

    __tablename__ = "sig_inspections"
    __table_args__ = (
        UniqueConstraint("format_id", "number", name="uq_sig_inspections_number"),
        Index("ix_sig_inspections_format_date", "format_id", "inspected_on"),
        Index("ix_sig_inspections_inspected_on", "inspected_on"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    format_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sig_formats.id", ondelete="RESTRICT"), nullable=False
    )
    format_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sig_format_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    format_code: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[str] = mapped_column(String(10), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    inspected_on: Mapped[date] = mapped_column(Date, nullable=False)
    site: Mapped[str | None] = mapped_column(String(150))
    subject: Mapped[str | None] = mapped_column(String(300))
    inspector_name: Mapped[str] = mapped_column(String(200), nullable=False)
    observations: Mapped[str | None] = mapped_column(Text)
    header: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    ok_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bad_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    na_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sig_inspection_imports.id", ondelete="SET NULL")
    )
    registered_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    registered_by_email: Mapped[str] = mapped_column(String(320), nullable=False)
    registered_by_name: Mapped[str | None] = mapped_column(String(200))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by: Mapped[str | None] = mapped_column(String(320))
    void_reason: Mapped[str | None] = mapped_column(String(500))


class SigInspectionFileModel(Base):
    """A document of the document manager linked to an inspection."""

    __tablename__ = "sig_inspection_files"

    inspection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sig_inspections.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    uploaded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
