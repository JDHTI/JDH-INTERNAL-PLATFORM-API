"""Tables of Nivel de servicio de proveedores: reasons, the copied orders and lines, what the
platform adds to them and the suppliers' delivery times."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class SupplierSlReasonModel(Base):
    """Why a line was late (``incumplimiento``) or short (``faltante``) and who answers for it."""

    __tablename__ = "supplier_sl_reasons"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('incumplimiento','faltante')", name="ck_supplier_sl_reasons_kind"
        ),
        UniqueConstraint("kind", "code", name="uq_supplier_sl_reasons_kind_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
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


class SupplierSlOrderModel(Base):
    """A purchase order of the warehouse (header): to find and check original orders."""

    __tablename__ = "supplier_sl_orders"
    __table_args__ = (Index("ix_supplier_sl_orders_document", "document"),)

    co: Mapped[str] = mapped_column(Text, primary_key=True)
    document: Mapped[str] = mapped_column(Text, primary_key=True)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    supplier_nit: Mapped[str | None] = mapped_column(Text)
    supplier_label: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(SmallInteger)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SupplierSlLineModel(Base):
    """A line of a fulfilled purchase order, copied by the daily job with its entries and the
    original order its reference points to.

    A line the warehouse stops giving goes away, unless the platform added something to it
    (a reason, an observation): then it stays ``voided`` and out of every figure.
    """

    __tablename__ = "supplier_sl_lines"
    __table_args__ = (
        Index("ix_supplier_sl_lines_fulfilled_on_co", "fulfilled_on", "co"),
        Index("ix_supplier_sl_lines_co_document", "co", "document"),
        Index("ix_supplier_sl_lines_supplier_nit", "supplier_nit"),
        Index("ix_supplier_sl_lines_sku", "sku"),
    )

    line_key: Mapped[str] = mapped_column(Text, primary_key=True)
    order_key: Mapped[str | None] = mapped_column(Text)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    co: Mapped[str] = mapped_column(Text, nullable=False)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fulfilled_on: Mapped[date] = mapped_column(Date, nullable=False)
    expected_on: Mapped[date | None] = mapped_column(Date)
    erp_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    warehouse: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    supplier_label: Mapped[str | None] = mapped_column(Text)
    supplier_nit: Mapped[str | None] = mapped_column(Text)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    qty_ordered: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    qty_received: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    qty_pending: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    value_ordered: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    value_pending: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    # The order's «Docto. referencia» and what the job found in it.
    reference: Mapped[str | None] = mapped_column(Text)
    reference_status: Mapped[str] = mapped_column(String(10), nullable=False, default="none")
    original_document: Mapped[str | None] = mapped_column(Text)
    original_co: Mapped[str | None] = mapped_column(Text)
    original_date: Mapped[date | None] = mapped_column(Date)
    # The purchase entries of the line.
    first_entry_on: Mapped[date | None] = mapped_column(Date)
    last_entry_on: Mapped[date | None] = mapped_column(Date)
    entry_documents: Mapped[str | None] = mapped_column(Text)
    voided: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SupplierSlLineMarkModel(Base):
    """What the platform adds to a line, apart from the copy so the job never overwrites it:
    the reason of the delay, the reason of the shortage and an observation."""

    __tablename__ = "supplier_sl_line_marks"
    __table_args__ = (
        Index("ix_supplier_sl_line_marks_delay_reason_id", "delay_reason_id"),
        Index("ix_supplier_sl_line_marks_shortage_reason_id", "shortage_reason_id"),
    )

    line_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey("supplier_sl_lines.line_key", ondelete="CASCADE"),
        primary_key=True,
    )
    delay_reason_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("supplier_sl_reasons.id", ondelete="RESTRICT")
    )
    delay_by: Mapped[str | None] = mapped_column(String(320))
    delay_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shortage_reason_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("supplier_sl_reasons.id", ondelete="RESTRICT")
    )
    shortage_by: Mapped[str | None] = mapped_column(String(320))
    shortage_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The shortage reason «AGOTADO» the job gives (2026-12-18): worked out again every run.
    shortage_automatic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    note: Mapped[str | None] = mapped_column(Text)
    note_by: Mapped[str | None] = mapped_column(String(320))
    note_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupplierSlOrderCorrectionModel(Base):
    """The original order typed by hand for an order: its date counts for all its lines."""

    __tablename__ = "supplier_sl_order_corrections"

    co: Mapped[str] = mapped_column(Text, primary_key=True)
    document: Mapped[str] = mapped_column(Text, primary_key=True)
    original_co: Mapped[str] = mapped_column(Text, nullable=False)
    original_document: Mapped[str] = mapped_column(Text, nullable=False)
    original_date: Mapped[date] = mapped_column(Date, nullable=False)
    corrected_by: Mapped[str] = mapped_column(String(320), nullable=False)
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SupplierSlLeadTimeModel(Base):
    """The days a supplier (NIT) takes to deliver in a C.O. («Tiempos de entrega Proveedor»)."""

    __tablename__ = "supplier_sl_lead_times"
    __table_args__ = (
        CheckConstraint("days IS NULL OR days >= 0", name="ck_supplier_sl_lead_times_days"),
        Index("ix_supplier_sl_lead_times_nit", "nit"),
    )

    co: Mapped[str] = mapped_column(Text, primary_key=True)
    nit: Mapped[str] = mapped_column(Text, primary_key=True)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    days: Mapped[int | None] = mapped_column(Integer)
    delivery_type: Mapped[str | None] = mapped_column(String(12))
    updated_by: Mapped[str | None] = mapped_column(String(320))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupplierSlMonthModel(Base):
    """A whole month of fulfilled orders copied once the window of the last days left it."""

    __tablename__ = "supplier_sl_months"

    period: Mapped[date] = mapped_column(Date, primary_key=True)
    lines: Mapped[int] = mapped_column(Integer, nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = [
    "SupplierSlLeadTimeModel",
    "SupplierSlLineMarkModel",
    "SupplierSlLineModel",
    "SupplierSlMonthModel",
    "SupplierSlOrderCorrectionModel",
    "SupplierSlOrderModel",
    "SupplierSlReasonModel",
]
