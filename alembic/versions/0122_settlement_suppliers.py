"""Suppliers that settle their supports at full value (Ajuste de criterios, BI 2026-12-14).

- ``supplier_settlement_rules``: one row per commercial supplier whose supports the order
  validator recomposes in full, whether the order carries the discount or not. Any other
  supplier counts only the discount the order carries, up to the support and never past the
  product's optimal margin.
- Seeded with the suppliers of the commercial master named Unilever (399, 1111, 1126) and
  Familia (233) that exist in the database; Kimberly is added from the screen once BI names
  its code.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0122_settlement_suppliers"
down_revision: str | Sequence[str] | None = "0121_request_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDED = ("233", "399", "1111", "1126")


def upgrade() -> None:
    """Create the table and seed Unilever and Familia."""

    op.create_table(
        "supplier_settlement_rules",
        sa.Column("supplier_code", sa.String(20), primary_key=True),
        sa.Column("supplier_name", sa.String(200)),
        sa.Column("note", sa.Text()),
        sa.Column("created_by", sa.String(320), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        sa.text(
            "INSERT INTO supplier_settlement_rules "
            "(supplier_code, supplier_name, note, created_by, created_at) "
            "SELECT code, left(name, 200), 'Liquida el apoyo completo (BI, 2026-12-14)', "
            "'migracion 0122', now() FROM commercial_suppliers WHERE code IN :codes"
        ).bindparams(sa.bindparam("codes", value=SEEDED, expanding=True))
    )


def downgrade() -> None:
    """Drop the table: every supplier counts its supports in full again."""

    op.drop_table("supplier_settlement_rules")
