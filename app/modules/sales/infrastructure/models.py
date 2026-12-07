"""The copy of the sales of Ventas y márgenes (migration 0112)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, Numeric, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class SalesDailyModel(Base):
    """``consumo.ventas`` summed by day, warehouse, reference, channel and discount flag."""

    __tablename__ = "sales_daily"
    __table_args__ = (
        Index("ix_sales_daily_co_day", "co", "day"),
        Index("ix_sales_daily_product_day", "product_key", "day"),
    )

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    co: Mapped[str] = mapped_column(Text, primary_key=True)
    warehouse: Mapped[str] = mapped_column(Text, primary_key=True)
    product_key: Mapped[str] = mapped_column(Text, primary_key=True)
    channel: Mapped[str] = mapped_column(Text, primary_key=True)
    discount: Mapped[bool] = mapped_column(Boolean, primary_key=True)
    sales: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    lines: Mapped[int] = mapped_column(Integer, nullable=False)


class SalesDailyLoadModel(Base):
    """A month the job copied."""

    __tablename__ = "sales_daily_loads"

    month: Mapped[date] = mapped_column(Date, primary_key=True)
    rows: Mapped[int] = mapped_column(Integer, nullable=False)
    sales: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesWarehouseModel(Base):
    """A warehouse with its operation center and segment (bp, bsp, promocional, otras)."""

    __tablename__ = "sales_warehouses"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    co: Mapped[str | None] = mapped_column(Text)
    segment: Mapped[str] = mapped_column(Text, nullable=False)


class SalesCenterModel(Base):
    """An operation center's name, for the rows of the view."""

    __tablename__ = "sales_centers"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
