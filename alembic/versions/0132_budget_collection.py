"""The commercial budget copies the collection (2026-12-17).

``collection_month_customers`` keeps a month's cash receipts by customer branch, copied from
``consumo.recaudos`` with the sales. ``sales_month_loads.collection`` is ``NULL`` for a month
copied before, so the job copies it again. A closed month keeps each cut's collection.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0132_budget_collection"
down_revision: str | Sequence[str] | None = "0131_price_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MONEY = sa.Numeric(20, 4)
_SNAPSHOT = ("current_collection", "average_collection", "last_year_collection")


def upgrade() -> None:
    """The collection table and columns."""

    op.create_table(
        "collection_month_customers",
        sa.Column("period", sa.String(7), primary_key=True),
        sa.Column("customer_key", sa.Text(), primary_key=True),
        sa.Column("amount", _MONEY, nullable=False),
        sa.Column("receipts", sa.Integer(), nullable=False),
    )
    op.add_column("sales_month_loads", sa.Column("collection", _MONEY, nullable=True))
    for name in _SNAPSHOT:
        op.add_column("sales_budget_snapshot_reps", sa.Column(name, _MONEY, nullable=True))


def downgrade() -> None:
    """Drop the collection."""

    for name in reversed(_SNAPSHOT):
        op.drop_column("sales_budget_snapshot_reps", name)
    op.drop_column("sales_month_loads", "collection")
    op.drop_table("collection_month_customers")
