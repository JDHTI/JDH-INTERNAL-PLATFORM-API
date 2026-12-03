"""The supplier involved in an internal request (producto o servicio no conforme).

A collaborator reporting a non-conformity may name the supplier involved by its NIT or its
legal name; the form can fill it from the legal supplier master, but it stays optional and
free text is kept as typed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0105_pqrsf_involved_supplier"
down_revision: str | Sequence[str] | None = "0104_pqrsf_intake_v2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the NIT and the legal name of the supplier involved."""

    op.add_column("pqrsf_requests", sa.Column("supplier_nit", sa.String(30)))
    op.add_column("pqrsf_requests", sa.Column("supplier_name", sa.String(300)))


def downgrade() -> None:
    """Drop them."""

    op.drop_column("pqrsf_requests", "supplier_name")
    op.drop_column("pqrsf_requests", "supplier_nit")
