"""Nivel de servicio counts by the day the order was fulfilled, not the day it was placed
(2026-12-02): an order placed today may be dispatched next month.

- ``service_level_lines.fulfilled_on`` (SIESA's ``f430_fecha_ts_cumplido``), first filled with
  the order date; the period indexes move to it.
- Every copied month is forgotten so the job reads them again whole, with their fulfilled day
  (reasons stay: they live apart, by line), and the ABCD ranks again.
- ``service_level_reports``: the Excel reports asked for, written in the background and kept in
  the bucket a few days.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0102_service_level_fulfilled_on"
down_revision: str | Sequence[str] | None = "0101_cost_supplier_novelties"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("service_level_lines", sa.Column("fulfilled_on", sa.Date()))
    op.execute("UPDATE service_level_lines SET fulfilled_on = order_date")
    op.alter_column("service_level_lines", "fulfilled_on", nullable=False)
    op.drop_index("ix_service_level_lines_order_date_co", table_name="service_level_lines")
    op.drop_index("ix_service_level_lines_pending", table_name="service_level_lines")
    op.create_index(
        "ix_service_level_lines_fulfilled_on_co", "service_level_lines", ["fulfilled_on", "co"]
    )
    op.create_index(
        "ix_service_level_lines_pending",
        "service_level_lines",
        ["fulfilled_on"],
        postgresql_where=sa.text("qty_pending > 0"),
    )
    op.create_index("ix_service_level_lines_order_date", "service_level_lines", ["order_date"])
    op.execute("DELETE FROM service_level_months")
    op.execute("DELETE FROM service_level_classes")
    op.execute("DELETE FROM service_level_class_runs")
    op.create_table(
        "service_level_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("since", sa.Date(), nullable=False),
        sa.Column("until", sa.Date(), nullable=False),
        sa.Column("filters", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("file_name", sa.String(255)),
        sa.Column("storage_key", sa.Text()),
        sa.Column("lines", sa.Integer()),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.Column("requested_by", sa.String(320), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('procesando','terminado','fallido')",
            name="ck_service_level_reports_status",
        ),
    )
    op.create_index(
        "ix_service_level_reports_requested_by",
        "service_level_reports",
        ["requested_by", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("service_level_reports")
    op.drop_index("ix_service_level_lines_order_date", table_name="service_level_lines")
    op.drop_index("ix_service_level_lines_pending", table_name="service_level_lines")
    op.drop_index("ix_service_level_lines_fulfilled_on_co", table_name="service_level_lines")
    op.create_index(
        "ix_service_level_lines_pending",
        "service_level_lines",
        ["order_date"],
        postgresql_where=sa.text("qty_pending > 0"),
    )
    op.create_index(
        "ix_service_level_lines_order_date_co", "service_level_lines", ["order_date", "co"]
    )
    op.drop_column("service_level_lines", "fulfilled_on")
