"""Reps hidden from the commercial budget board (``sales_budget_hidden_reps``).

One list for everyone and every month: reps left in the master, inactive ones or zones with
nothing to budget. A hidden rep with no sale and no budget in a month is out of that month's
table, totals and close; one that sells or gets a budget counts again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0119_sales_budget_hidden_reps"
down_revision: str | Sequence[str] | None = "0118_app_monitoring_pipol"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table."""

    op.create_table(
        "sales_budget_hidden_reps",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("hidden_by", sa.String(length=320), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Drop the table."""

    op.drop_table("sales_budget_hidden_reps")
