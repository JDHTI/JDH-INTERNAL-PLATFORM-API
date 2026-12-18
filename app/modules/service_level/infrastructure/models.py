"""Tables of Nivel de servicio: reasons, the copied order lines, their reasons and the classes."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class ServiceLevelReasonModel(Base):
    """Why a line was not served («AGOTADO PROVEEDOR») and who answers for it («PROVEEDOR»)."""

    __tablename__ = "service_level_reasons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    responsible: Mapped[str] = mapped_column(String(60), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ServiceLevelLineModel(Base):
    """A line of a fulfilled sales order, copied from the warehouse by the daily job.

    ``line_key`` is the warehouse's key of the SIESA line. A line the warehouse stops giving goes
    away, unless it has a reason: then it stays ``voided`` and out of every figure.
    """

    __tablename__ = "service_level_lines"
    __table_args__ = (
        # The figures go by the fulfilled day; the sync replaces the days by order date.
        Index("ix_service_level_lines_fulfilled_on_co", "fulfilled_on", "co"),
        Index(
            "ix_service_level_lines_pending",
            "fulfilled_on",
            postgresql_where=text("qty_pending > 0"),
        ),
        Index("ix_service_level_lines_order_date", "order_date"),
        Index("ix_service_level_lines_order_key", "order_key"),
        Index("ix_service_level_lines_sku", "sku"),
        Index("ix_service_level_lines_customer_nit", "customer_nit"),
        Index("ix_service_level_lines_supplier_code", "supplier_code"),
        Index("ix_service_level_lines_seller_key", "seller_key"),
    )

    line_key: Mapped[str] = mapped_column(Text, primary_key=True)
    order_key: Mapped[str] = mapped_column(Text, nullable=False)
    document: Mapped[str | None] = mapped_column(Text)
    co: Mapped[str | None] = mapped_column(Text)
    co_name: Mapped[str | None] = mapped_column(Text)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    # The day SIESA closed the order as «Cumplido» (2026-12-02).
    fulfilled_on: Mapped[date] = mapped_column(Date, nullable=False)
    erp_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    warehouse_code: Mapped[str | None] = mapped_column(Text)
    warehouse_name: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    supplier_code: Mapped[str | None] = mapped_column(Text)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    customer_key: Mapped[str | None] = mapped_column(Text)
    customer_nit: Mapped[str | None] = mapped_column(Text)
    customer_name: Mapped[str | None] = mapped_column(Text)
    customer_branch: Mapped[str | None] = mapped_column(Text)
    seller_key: Mapped[str | None] = mapped_column(Text)
    seller_name: Mapped[str | None] = mapped_column(Text)
    qty_ordered: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    qty_dispatched: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    qty_pending: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    value_ordered: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    value_pending: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    voided: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ServiceLevelLineReasonModel(Base):
    """The one reason of a pending line, apart from the copy so the job never overwrites it."""

    __tablename__ = "service_level_line_reasons"
    __table_args__ = (Index("ix_service_level_line_reasons_reason_id", "reason_id"),)

    line_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey("service_level_lines.line_key", ondelete="CASCADE"),
        primary_key=True,
    )
    reason_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("service_level_reasons.id", ondelete="RESTRICT"),
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(Text)
    assigned_by: Mapped[str] = mapped_column(String(320), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Given by the rules (2026-12-18): every run works it out again. A person's never changes.
    automatic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )


class ServiceLevelSupplyTypeModel(Base):
    """MTS or MTO of a product with sales in a C.O. (2026-12-18); one missing is MTO.

    Only the result is kept; every calculation replaces the whole table.
    """

    __tablename__ = "service_level_supply_types"
    __table_args__ = (
        CheckConstraint(
            "supply_type IN ('MTS','MTO')", name="ck_service_level_supply_types_supply_type"
        ),
    )

    co: Mapped[str] = mapped_column(String(20), primary_key=True)
    sku: Mapped[str] = mapped_column(Text, primary_key=True)
    supply_type: Mapped[str] = mapped_column(String(3), nullable=False)
    months_with_sales: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    by_description: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ServiceLevelSupplyRunModel(Base):
    """One calculation of the MTS / MTO types: the closed months it read and how many of each."""

    __tablename__ = "service_level_supply_runs"
    __table_args__ = (Index("ix_service_level_supply_runs_computed_at", "computed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    period_from: Mapped[date] = mapped_column(Date, nullable=False)
    period_to: Mapped[date] = mapped_column(Date, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    computed_by: Mapped[str | None] = mapped_column(String(320))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class ServiceLevelClassModel(Base):
    """The ABCD class of a product in a C.O. or of a customer's NIT (``co`` empty).

    Only the result is kept; every calculation replaces the whole table.
    """

    __tablename__ = "service_level_classes"
    __table_args__ = (
        CheckConstraint("kind IN ('producto','cliente')", name="ck_service_level_classes_kind"),
        CheckConstraint("abcd IN ('A','B','C','D')", name="ck_service_level_classes_abcd"),
        Index("ix_service_level_classes_kind_key", "kind", "key"),
    )

    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    co: Mapped[str] = mapped_column(String(20), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    share: Mapped[Decimal] = mapped_column(Numeric(14, 12), nullable=False)
    cumulative: Mapped[Decimal] = mapped_column(Numeric(14, 12), nullable=False)
    abcd: Mapped[str] = mapped_column(String(1), nullable=False)


class ServiceLevelClassRunModel(Base):
    """One calculation of the classes: the closed months it read and the count of each class."""

    __tablename__ = "service_level_class_runs"
    __table_args__ = (Index("ix_service_level_class_runs_computed_at", "computed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    period_from: Mapped[date] = mapped_column(Date, nullable=False)
    period_to: Mapped[date] = mapped_column(Date, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # ``None``: the daily job.
    computed_by: Mapped[str | None] = mapped_column(String(320))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class ServiceLevelMonthModel(Base):
    """A whole month copied from the warehouse once the window of the last days left it."""

    __tablename__ = "service_level_months"

    period: Mapped[date] = mapped_column(Date, primary_key=True)
    lines: Mapped[int] = mapped_column(Integer, nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ServiceLevelReasonUploadModel(Base):
    """An upload of the area's workbook of pending lines, with what it did.

    It runs in the background; the file itself is not kept.
    """

    __tablename__ = "service_level_reason_uploads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('procesando','terminada','fallida')",
            name="ck_service_level_reason_uploads_status",
        ),
        Index("ix_service_level_reason_uploads_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # ``False``: a simulation that writes nothing.
    apply: Mapped[bool] = mapped_column(Boolean, nullable=False)
    overwrite: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServiceLevelReportModel(Base):
    """An Excel report asked for: written in the background and kept in the bucket a few days."""

    __tablename__ = "service_level_reports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('procesando','terminado','fallido')",
            name="ck_service_level_reports_status",
        ),
        Index("ix_service_level_reports_requested_by", "requested_by", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    since: Mapped[date] = mapped_column(Date, nullable=False)
    until: Mapped[date] = mapped_column(Date, nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    file_name: Mapped[str | None] = mapped_column(String(255))
    storage_key: Mapped[str | None] = mapped_column(Text)
    lines: Mapped[int | None] = mapped_column(Integer)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = [
    "ServiceLevelClassModel",
    "ServiceLevelReportModel",
    "ServiceLevelClassRunModel",
    "ServiceLevelMonthModel",
    "ServiceLevelReasonUploadModel",
    "ServiceLevelLineModel",
    "ServiceLevelLineReasonModel",
    "ServiceLevelReasonModel",
    "ServiceLevelSupplyRunModel",
    "ServiceLevelSupplyTypeModel",
]
