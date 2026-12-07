"""A restricted creator's seller codes on each quotation and list update (2026-12-04).

- ``quotations.seller_scope``: the seller codes of a salesperson or a coordinator who created
  it. Every rebuild (refresh, the validator's, the background sales) reads only the branches
  of those codes. ``NULL``: the whole customer or list, as BI and directors see it, and every
  quotation created before.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0110_quotation_seller_scope"
down_revision: str | Sequence[str] | None = "0109_cost_transition"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("quotations", sa.Column("seller_scope", postgresql.ARRAY(sa.String(length=20))))


def downgrade() -> None:
    op.drop_column("quotations", "seller_scope")
