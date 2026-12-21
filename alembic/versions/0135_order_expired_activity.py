"""Order validation lines remember an ended temporary activity (2026-12-21).

- ``order_validation_lines.expired_activity``: the reference had a temporary activity for the
  line that ended before the validation. The line was judged as a normal product and its
  discount is only marked («actividad vencida»). Lines validated before stay false until the
  file is revalidated.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Up to 32 characters: ``alembic_version.version_num`` is a varchar(32).
revision: str = "0135_order_expired_activity"
down_revision: str | Sequence[str] | None = "0134_service_level_auto_reasons"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """The mark of an ended temporary activity on each line."""

    op.add_column(
        "order_validation_lines",
        sa.Column(
            "expired_activity", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )


def downgrade() -> None:
    """Drop the mark."""

    op.drop_column("order_validation_lines", "expired_activity")
