"""Nivel de servicio: the reason «PROMOCIONAL» (COMERCIAL), which the daily job gives on its own
to the pending lines sold at a unit value of at most $1 (2026-12-07).
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0111_service_level_promotional"
down_revision: str | Sequence[str] | None = "0110_quotation_seller_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "promocional"


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO service_level_reasons "
            "(id, code, name, responsible, is_active, sort_order) "
            "SELECT :id, :code, 'PROMOCIONAL', 'COMERCIAL', true, "
            "COALESCE(MAX(sort_order), 0) + 10 FROM service_level_reasons "
            "ON CONFLICT (code) DO UPDATE SET is_active = true"
        ).bindparams(id=uuid4(), code=CODE)
    )


def downgrade() -> None:
    reason = "(SELECT id FROM service_level_reasons WHERE code = :code)"
    op.execute(
        sa.text(f"DELETE FROM service_level_line_reasons WHERE reason_id = {reason}").bindparams(
            code=CODE
        )
    )
    op.execute(
        sa.text("DELETE FROM service_level_reasons WHERE code = :code").bindparams(code=CODE)
    )
