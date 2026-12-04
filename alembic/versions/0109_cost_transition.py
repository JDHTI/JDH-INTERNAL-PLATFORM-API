"""A price goes down once, when the costs agree (2026-12-04).

- ``quotation_lines.latest_increase_cost``: the new cost of the SKU's latest price increase,
  loaded in SIESA or not, the third value the inventory cost is compared with.
- ``quotation_lines.cost_transition``: inventory, quotation and latest increase do not agree
  yet (more than ``QUOTATIONS_COST_CONVERGENCE_PCT`` apart), so the suggested price keeps the
  current one instead of a lower one. Existing lines start ``false``: they keep their
  suggestion until they are recalculated (the main lists, at the next sync).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0109_cost_transition"
down_revision: str | Sequence[str] | None = "0108_comercial_role_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("quotation_lines", sa.Column("latest_increase_cost", sa.Numeric(18, 4)))
    op.add_column(
        "quotation_lines",
        sa.Column("cost_transition", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("quotation_lines", "cost_transition")
    op.drop_column("quotation_lines", "latest_increase_cost")
