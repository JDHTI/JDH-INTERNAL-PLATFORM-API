"""Comercial's «Coordinador» manages the quoter (2026-12-10).

The role goes from ``read`` to ``manage`` on ``cotizador``: it edits what its team creates
(``creator_seller_codes``, ``0115``), temporary-customer and empty quotations included, and
quotes too. It still validates nothing. An administrator may change it back in
``/ti/administracion/permisos``. A database without the role (or without its grant on the
quoter) is left alone.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0116_coordinator_quoter"
down_revision: str | Sequence[str] | None = "0115_quotation_customer_states"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _coordinator_quoter(action: str) -> None:
    op.execute(
        sa.text(
            "UPDATE area_role_permissions p SET action = :action, updated_at = now() "
            "FROM area_roles r JOIN areas a ON a.id = r.area_id "
            "WHERE p.role_id = r.id AND a.slug = 'comercial' "
            "AND lower(r.name) = 'coordinador' AND p.module = 'cotizador'"
        ).bindparams(action=action)
    )


def upgrade() -> None:
    _coordinator_quoter("manage")


def downgrade() -> None:
    _coordinator_quoter("read")
