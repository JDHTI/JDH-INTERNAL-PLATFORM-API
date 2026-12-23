"""The collection by account and document (2026-12-23).

``sales_month_loads.collection_rule`` says which rule a month's collection was copied with.
``NULL`` is the rule of 0132 (every receipt's received value): the next copy reads those months
again from ``consumo.recaudos_cuentas``. The picture of a closed month does not change.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0138_collection_rule"
down_revision: str | Sequence[str] | None = "0137_customer_delegations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """The rule of each month's collection."""

    op.add_column("sales_month_loads", sa.Column("collection_rule", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Drop the rule."""

    op.drop_column("sales_month_loads", "collection_rule")
