"""Internal requests may ask a price (2026-12-16).

Each SKU of a JDH internal request asks a margin (as before) or a price per inventory unit,
without IVA: ``mode``, ``requested_price`` and ``approved_price``. A price item keeps the margin
its price leaves when the cost is known, so ``requested_margin_pct`` becomes nullable.
Approving a price creates a «Precio mínimo autorizado» (``precio_minimo``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0131_price_requests"
down_revision: str | Sequence[str] | None = "0130_min_price_exception"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "internal_support_request_items"


def upgrade() -> None:
    """The item's mode and prices."""

    op.add_column(
        TABLE, sa.Column("mode", sa.Text(), nullable=False, server_default=sa.text("'margen'"))
    )
    op.add_column(TABLE, sa.Column("requested_price", sa.Numeric(18, 4), nullable=True))
    op.add_column(TABLE, sa.Column("approved_price", sa.Numeric(18, 4), nullable=True))
    op.alter_column(TABLE, "requested_margin_pct", existing_type=sa.Numeric(10, 6), nullable=True)
    op.create_check_constraint(
        "ck_internal_support_request_items_mode",
        TABLE,
        "(mode = 'margen' AND requested_margin_pct IS NOT NULL) OR "
        "(mode = 'precio' AND requested_price > 0)",
    )
    op.create_check_constraint(
        "ck_internal_support_request_items_approved_price",
        TABLE,
        "approved_price IS NULL OR approved_price > 0",
    )


def downgrade() -> None:
    """Back to margin-only requests (fails while a price item exists)."""

    op.drop_constraint("ck_internal_support_request_items_approved_price", TABLE, type_="check")
    op.drop_constraint("ck_internal_support_request_items_mode", TABLE, type_="check")
    op.alter_column(TABLE, "requested_margin_pct", existing_type=sa.Numeric(10, 6), nullable=False)
    op.drop_column(TABLE, "approved_price")
    op.drop_column(TABLE, "requested_price")
    op.drop_column(TABLE, "mode")
