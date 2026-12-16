"""Margin requests assigned to a coordinator or director (2026-12-16).

Whoever asks an authorized margin picks a coordinator or director of the commercial master;
that person decides it (BI still decides every request). A request assigned to a director whose
requests the administrators decide keeps ``approver_admins``. Requests asked before keep no
approver: BI decides them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0127_internal_request_approver"
down_revision: str | Sequence[str] | None = "0126_full_value_suppliers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "internal_support_requests"


def upgrade() -> None:
    """Add the approver of a request."""

    op.add_column(TABLE, sa.Column("approver_code", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("approver_name", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("approver_email", sa.String(320), nullable=True))
    op.add_column(TABLE, sa.Column("approver_role", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("approver_team", sa.Text(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("approver_admins", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "ix_internal_support_requests_approver_created",
        TABLE,
        ["approver_email", "created_at"],
    )


def downgrade() -> None:
    """Drop the approver of a request."""

    op.drop_index("ix_internal_support_requests_approver_created", table_name=TABLE)
    for column in (
        "approver_admins",
        "approver_team",
        "approver_role",
        "approver_email",
        "approver_name",
        "approver_code",
    ):
        op.drop_column(TABLE, column)
