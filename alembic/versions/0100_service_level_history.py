"""Nivel de servicio: only PV and PVR orders, the history copied month by month and the upload of
the area's reasons (2026-11-30).

- The lines of other documents («OR») leave the copy, their reasons with them; the ABCD classes
  are dropped so the next run ranks again without them.
- ``service_level_months``: the whole months the job already copied (it goes back to 2024 a few
  months per run).
- ``service_level_reason_uploads``: every upload of the area's workbook and its report.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0100_service_level_history"
down_revision: str | Sequence[str] | None = "0099_training_route_users"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.execute(
        "DELETE FROM service_level_lines "
        "WHERE split_part(coalesce(document, ''), '-', 1) NOT IN ('PV', 'PVR')"
    )
    op.execute("DELETE FROM service_level_classes")
    op.execute("DELETE FROM service_level_class_runs")
    op.create_table(
        "service_level_months",
        sa.Column("period", sa.Date(), primary_key=True),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("loaded_at", _TS, nullable=False),
    )
    op.create_table(
        "service_level_reason_uploads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("apply", sa.Boolean(), nullable=False),
        sa.Column("overwrite", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("report", postgresql.JSONB()),
        sa.Column("error", sa.Text()),
        sa.Column("uploaded_by", sa.String(320), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("finished_at", _TS),
        sa.CheckConstraint(
            "status IN ('procesando','terminada','fallida')",
            name="ck_service_level_reason_uploads_status",
        ),
    )
    op.create_index(
        "ix_service_level_reason_uploads_created_at",
        "service_level_reason_uploads",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_table("service_level_reason_uploads")
    op.drop_table("service_level_months")
