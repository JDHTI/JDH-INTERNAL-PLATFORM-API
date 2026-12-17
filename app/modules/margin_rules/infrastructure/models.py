"""Tables of Ajuste de márgenes (migration ``0133_margin_rules``)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class SupplierMarginModel(Base):
    """The margins of a commercial supplier by channel (``products.commercial_supplier_code``)."""

    __tablename__ = "supplier_margins"

    supplier_code: Mapped[str] = mapped_column(String(20), primary_key=True)
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    margin_food: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    margin_wholesale: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    margin_mass_food: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    margin_market: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarginExceptionModel(Base):
    """A margin that replaces the supplier's for a SKU, group, subcategory or category."""

    __tablename__ = "margin_exceptions"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('sku', 'grupo', 'subcategoria', 'categoria')",
            name="ck_margin_exceptions_scope",
        ),
        CheckConstraint(
            "channel IS NULL OR channel IN ('food', 'mayoristas', 'masivo_food')",
            name="ck_margin_exceptions_channel",
        ),
        CheckConstraint("margin > 0 AND margin < 1", name="ck_margin_exceptions_margin"),
        CheckConstraint(
            "scope <> 'sku' OR supplier_code IS NOT NULL",
            name="ck_margin_exceptions_sku_supplier",
        ),
        # One active rule per supplier (or general), scope, value and channel (or all).
        Index(
            "uq_margin_exceptions_active",
            text("coalesce(supplier_code, '')"),
            "scope",
            "value_key",
            text("coalesce(channel, '')"),
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    supplier_code: Mapped[str | None] = mapped_column(String(20))
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    # ``value`` normalized (no accents, lower case): what products match against.
    value_key: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str | None] = mapped_column(String(20))
    margin: Mapped[Decimal] = mapped_column(Numeric(8, 6), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarginRuleStateModel(Base):
    """One row: whether BI turned the rules on. Until then no product margin is written, so
    the deploy (no supplier margins yet) never wipes the margins in force."""

    __tablename__ = "margin_rule_state"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    is_live: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarginRuleChangeModel(Base):
    """Every change of a supplier margin or an exception, and every recompute."""

    __tablename__ = "margin_rule_changes"
    __table_args__ = (Index("ix_margin_rule_changes_at", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    entity: Mapped[str] = mapped_column(String(20), nullable=False)
    ref: Mapped[str] = mapped_column(String(60), nullable=False)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actor: Mapped[str] = mapped_column(String(320), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
