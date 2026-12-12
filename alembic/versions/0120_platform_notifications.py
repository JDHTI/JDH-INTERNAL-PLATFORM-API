"""Notices of the platform's modules to other areas (``notify``), and their routing.

- ``notifications`` gains ``type_key`` (the type of the code catalog), ``data`` and
  ``actor_user_id`` (who raised it).
- ``notification_recipients`` may point to a platform user instead of an employee (a person
  without a directory employee still gets a business notice), records the area it reached
  them through and the page it opens, and ``dismissed_at`` (the person removed it).
- ``notification_type_settings`` / ``notification_routes``: TI's choice of the areas that
  receive each type; without a settings row the catalog default applies.

Existing rows keep their employee; nothing is backfilled.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0120_platform_notifications"
down_revision: str | Sequence[str] | None = "0119_sales_budget_hidden_reps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TZ = sa.DateTime(timezone=True)
_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    """Add the columns and the routing tables."""

    op.add_column("notifications", sa.Column("type_key", sa.String(length=80), nullable=True))
    op.add_column(
        "notifications", sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("notifications", sa.Column("actor_user_id", _UUID, nullable=True))
    op.create_foreign_key(
        "notifications_actor_user_id_fkey",
        "notifications",
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_notifications_type_key", "notifications", ["type_key"])

    op.alter_column("notification_recipients", "employee_id", nullable=True)
    op.add_column("notification_recipients", sa.Column("user_id", _UUID, nullable=True))
    op.add_column("notification_recipients", sa.Column("area_id", _UUID, nullable=True))
    op.add_column(
        "notification_recipients", sa.Column("href", sa.String(length=500), nullable=True)
    )
    op.add_column("notification_recipients", sa.Column("dismissed_at", _TZ, nullable=True))
    op.create_foreign_key(
        "notification_recipients_user_id_fkey",
        "notification_recipients",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "notification_recipients_area_id_fkey",
        "notification_recipients",
        "areas",
        ["area_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_notification_recipients_person",
        "notification_recipients",
        "employee_id IS NOT NULL OR user_id IS NOT NULL",
    )
    op.create_index(
        "uq_notification_recipients_user",
        "notification_recipients",
        ["notification_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_notification_recipients_user_open",
        "notification_recipients",
        ["user_id", "created_at"],
        postgresql_where=sa.text("dismissed_at IS NULL"),
    )

    op.create_table(
        "notification_type_settings",
        sa.Column("type_key", sa.String(length=80), primary_key=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "updated_by",
            _UUID,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", _TZ, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "notification_routes",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "type_key",
            sa.String(length=80),
            sa.ForeignKey("notification_type_settings.type_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("area_id", _UUID, sa.ForeignKey("areas.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "created_by",
            _UUID,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", _TZ, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("type_key", "area_id", name="uq_notification_routes_type_area"),
    )


def downgrade() -> None:
    """Drop the routing and the platform recipients (their rows go with them)."""

    op.drop_table("notification_routes")
    op.drop_table("notification_type_settings")
    op.drop_index("ix_notification_recipients_user_open", table_name="notification_recipients")
    op.drop_index("uq_notification_recipients_user", table_name="notification_recipients")
    op.drop_constraint(
        "ck_notification_recipients_person", "notification_recipients", type_="check"
    )
    # A recipient without an employee cannot survive ``employee_id NOT NULL``.
    op.execute("DELETE FROM notification_recipients WHERE employee_id IS NULL")
    op.drop_constraint(
        "notification_recipients_area_id_fkey", "notification_recipients", type_="foreignkey"
    )
    op.drop_constraint(
        "notification_recipients_user_id_fkey", "notification_recipients", type_="foreignkey"
    )
    op.drop_column("notification_recipients", "dismissed_at")
    op.drop_column("notification_recipients", "href")
    op.drop_column("notification_recipients", "area_id")
    op.drop_column("notification_recipients", "user_id")
    op.alter_column("notification_recipients", "employee_id", nullable=False)
    op.drop_index("ix_notifications_type_key", table_name="notifications")
    op.drop_constraint("notifications_actor_user_id_fkey", "notifications", type_="foreignkey")
    op.drop_column("notifications", "actor_user_id")
    op.drop_column("notifications", "data")
    op.drop_column("notifications", "type_key")
