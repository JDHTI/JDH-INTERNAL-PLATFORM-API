"""Training routes assigned to people directly (Rutas de formación, 2026-11-30).

``training_route_users``: whoever manages a route assigns it to particular people, whatever
their area. They see the whole route, every section. The assignment by area and role stays.
Removing an assignment keeps the person's attendance and attempts.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0099_training_route_users"
down_revision: str | Sequence[str] | None = "0098_training_routes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    """Create the direct assignments."""

    op.create_table(
        "training_route_users",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "route_id",
            _UUID,
            sa.ForeignKey("training_routes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("assigned_by", sa.String(320), nullable=False),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("route_id", "user_id", name="uq_training_route_users_route_user"),
    )
    op.create_index("ix_training_route_users_user_id", "training_route_users", ["user_id"])


def downgrade() -> None:
    """Drop the direct assignments."""

    op.drop_table("training_route_users")
