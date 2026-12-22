"""Seguimiento de ventas: the month's sales by customer, reference and C.O. (2026-12-21).

- ``sales_month_lines``: the detail behind ``sales_month_customers``, copied by the same job.
- ``sales_month_loads.detail_lines``: how many rows a month's detail has; ``NULL`` is a month
  copied before it, which the next runs of the job complete.
- ``sales_tracking_assignments``: who had each customer when a month was closed, for the
  customers of its five months.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0136_sales_tracking"
down_revision: str | Sequence[str] | None = "0135_order_expired_activity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MONEY = sa.Numeric(20, 4)


def upgrade() -> None:
    """The month's lines, their count in the load and the frozen assignment."""

    op.create_table(
        "sales_month_lines",
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("customer_key", sa.Text(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("co", sa.Text(), nullable=False),
        sa.Column("net", _MONEY, nullable=False),
        sa.Column("cost", _MONEY, nullable=False),
        sa.Column("quantity", _MONEY, nullable=False),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("period", "customer_key", "sku", "co"),
    )
    op.create_index("ix_sales_month_lines_sku", "sales_month_lines", ["period", "sku"])
    op.create_table(
        "sales_tracking_assignments",
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("customer_key", sa.Text(), nullable=False),
        sa.Column("salesperson_code", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("period", "customer_key"),
    )
    op.add_column("sales_month_loads", sa.Column("detail_lines", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Drop the detail and the frozen assignment."""

    op.drop_column("sales_month_loads", "detail_lines")
    op.drop_table("sales_tracking_assignments")
    op.drop_index("ix_sales_month_lines_sku", table_name="sales_month_lines")
    op.drop_table("sales_month_lines")
