"""The OM takes the P.06.F.04 V1 boxes: «Causa de la OM», «Acción tomada» and observations.

- ``om_cause``: one of the eleven causes of the format (it starts from the case's cause).
- ``actions_taken``: the «Acción tomada» boxes marked.
- ``observations``: the format's observations; empty prints its default text.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0106_pqrsf_om_v1_format"
down_revision: str | Sequence[str] | None = "0105_pqrsf_involved_supplier"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "pqrsf_improvement_opportunities"


def upgrade() -> None:
    """Add the cause, the actions taken and the observations of the OM."""

    op.add_column(_TABLE, sa.Column("om_cause", sa.String(30)))
    op.add_column(
        _TABLE,
        sa.Column(
            "actions_taken",
            postgresql.ARRAY(sa.String(30)),
            nullable=False,
            server_default="{}",
        ),
    )
    op.add_column(_TABLE, sa.Column("observations", sa.Text()))


def downgrade() -> None:
    """Drop them."""

    op.drop_column(_TABLE, "observations")
    op.drop_column(_TABLE, "actions_taken")
    op.drop_column(_TABLE, "om_cause")
