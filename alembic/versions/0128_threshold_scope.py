"""Where a retained orders file's margin threshold acts (2026-12-16).

One threshold per file, one scope or the other: ``pedido`` (the order margin, as before) or
``item`` (each line's margin). Every stored file keeps ``pedido``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0128_threshold_scope"
down_revision: str | Sequence[str] | None = "0127_internal_request_approver"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "order_validation_batches"
CHECK = "ck_order_validation_batches_threshold_scope"


def upgrade() -> None:
    """Add the scope of the threshold."""

    op.add_column(
        TABLE,
        sa.Column("margin_threshold_scope", sa.String(10), nullable=False, server_default="pedido"),
    )
    op.create_check_constraint(CHECK, TABLE, "margin_threshold_scope IN ('pedido', 'item')")


def downgrade() -> None:
    """Drop the scope of the threshold."""

    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "margin_threshold_scope")
