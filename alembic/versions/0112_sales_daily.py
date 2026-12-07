"""Ventas y márgenes (Ventas e inventarios, 2026-12-07): the copy of the sales.

- ``sales_daily``: ``consumo.ventas`` summed by day, dispatching warehouse, reference, the
  customer's channel and whether the line is the commercial-discount article; some 100 000 rows
  a month. The daily job replaces a whole month at a time.
- ``sales_daily_loads``: the months copied, with their rows, sale and cost.
- ``sales_warehouses`` and ``sales_centers``: the warehouses with their C.O. and segment, and the
  operation centers' names, replaced at every run.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0112_sales_daily"
down_revision: str | Sequence[str] | None = "0111_service_level_promotional"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MONEY = sa.Numeric(18, 2)


def upgrade() -> None:
    op.create_table(
        "sales_daily",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("warehouse", sa.Text(), nullable=False),
        sa.Column("product_key", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("discount", sa.Boolean(), nullable=False),
        sa.Column("co", sa.Text(), nullable=False),
        sa.Column("sales", _MONEY, nullable=False),
        sa.Column("cost", _MONEY, nullable=False),
        sa.Column("qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(
            "day",
            "co",
            "warehouse",
            "product_key",
            "channel",
            "discount",
            name="pk_sales_daily",
        ),
    )
    op.create_index("ix_sales_daily_co_day", "sales_daily", ["co", "day"])
    op.create_index("ix_sales_daily_product_day", "sales_daily", ["product_key", "day"])
    op.create_table(
        "sales_daily_loads",
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("sales", _MONEY, nullable=False),
        sa.Column("cost", _MONEY, nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sales_warehouses",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("co", sa.Text(), nullable=True),
        sa.Column("segment", sa.Text(), nullable=False),
    )
    op.create_table(
        "sales_centers",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sales_centers")
    op.drop_table("sales_warehouses")
    op.drop_table("sales_daily_loads")
    op.drop_index("ix_sales_daily_product_day", table_name="sales_daily")
    op.drop_index("ix_sales_daily_co_day", table_name="sales_daily")
    op.drop_table("sales_daily")
