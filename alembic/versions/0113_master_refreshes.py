"""Actualización de maestros (Maestros generales, 2026-12-07): the refreshes of a DWH master.

- ``master_refreshes``: every refresh a person asked for (who, what, when), the DWH run it
  followed and how it ended. At most one open refresh per master.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0113_master_refreshes"
down_revision: str | Sequence[str] | None = "0112_sales_daily"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "master_refreshes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("master", sa.String(40), nullable=False),
        sa.Column("sequence", sa.String(80), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("requested_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requested_at", _TS, nullable=False),
        sa.Column("launched_at", _TS, nullable=True),
        sa.Column("dwh_requested_at", _TS, nullable=True),
        sa.Column("joined", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("corrida_id", sa.Text(), nullable=True),
        sa.Column("started_at", _TS, nullable=True),
        sa.Column("data_ready_at", _TS, nullable=True),
        sa.Column("finished_at", _TS, nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "follow_up_jobs",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("notified_at", _TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('esperando', 'en_cola', 'corriendo', 'exitosa', 'fallida')",
            name="ck_master_refreshes_status",
        ),
    )
    op.create_index("ix_master_refreshes_requested_at", "master_refreshes", ["requested_at"])
    op.create_index(
        "ix_master_refreshes_master_requested_at",
        "master_refreshes",
        ["master", "requested_at"],
    )
    op.create_index(
        "uq_master_refreshes_open",
        "master_refreshes",
        ["master"],
        unique=True,
        postgresql_where=sa.text("status IN ('esperando', 'en_cola', 'corriendo')"),
    )


def downgrade() -> None:
    op.drop_index("uq_master_refreshes_open", table_name="master_refreshes")
    op.drop_index("ix_master_refreshes_master_requested_at", table_name="master_refreshes")
    op.drop_index("ix_master_refreshes_requested_at", table_name="master_refreshes")
    op.drop_table("master_refreshes")
