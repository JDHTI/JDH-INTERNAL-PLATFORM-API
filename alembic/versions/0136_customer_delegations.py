"""Delegación de clientes (2026-12-21): user classifications and delegated salespeople.

- ``user_classifications``: the editable catalog (Supernumerario, Reemplazo, Asesora de call
  center). Its ``access_level`` is ``all`` (every customer, only in the quoter) or ``assigned``
  (the customers of the salespeople delegated to the person).
- ``classified_users``: one classification in force per person (closed, never deleted).
- ``seller_delegations``: the salespeople delegated to a person, with a mandatory last day.
- ``quotations.delegated_seller_codes``: the delegated codes a quotation or list update was
  made with, so the holder and their coordinator reach it and the delegate is left reading it
  once the delegation ends.

Nothing existing is filled. The downgrade drops the column and the three tables.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0136_customer_delegations"
# The validator's ended temporary activity (#234). PR #235 renames it to
# ``0135_order_expired_activity``: whichever merges second follows the other.
down_revision: str | Sequence[str] | None = "0135_order_lines_expired_activity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WHEN = sa.DateTime(timezone=True)
_USER = postgresql.UUID(as_uuid=True)

# Fixed ids, so the seeds are the same in every database.
_SEEDS = (
    (
        UUID("6f1d3c55-8a3e-4b8e-9b1a-0c2f5d7e9a01"),
        "supernumerario",
        "Supernumerario",
        "Cubre a los vendedores que se le asignen.",
        "assigned",
    ),
    (
        UUID("6f1d3c55-8a3e-4b8e-9b1a-0c2f5d7e9a02"),
        "reemplazo",
        "Reemplazo",
        "Reemplaza a un vendedor por un tiempo (vacaciones, incapacidad).",
        "assigned",
    ),
    (
        UUID("6f1d3c55-8a3e-4b8e-9b1a-0c2f5d7e9a03"),
        "asesora-de-call-center",
        "Asesora de call center",
        "Cotiza a cualquier cliente; en actualización de listas, solo los vendedores asignados.",
        "all",
    ),
)


def _audit_columns() -> list[sa.Column]:
    return [
        sa.Column(
            "created_by_id", _USER, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("created_at", _WHEN, nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    """The three tables, their seeds and the quotations' delegated codes."""

    classifications = op.create_table(
        "user_classifications",
        sa.Column("id", _USER, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("key", sa.String(50), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(300)),
        sa.Column("access_level", sa.String(10), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_audit_columns(),
        sa.Column(
            "updated_by_id", _USER, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("updated_at", _WHEN, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("key", name="uq_user_classifications_key"),
        sa.UniqueConstraint("name", name="uq_user_classifications_name"),
        sa.CheckConstraint(
            "access_level IN ('all', 'assigned')", name="ck_user_classifications_access_level"
        ),
    )
    op.create_table(
        "classified_users",
        sa.Column("id", _USER, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", _USER, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "classification_id",
            _USER,
            sa.ForeignKey("user_classifications.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date()),
        sa.Column("note", sa.String(300)),
        *_audit_columns(),
        sa.Column("ended_at", _WHEN),
        sa.Column(
            "ended_by_id", _USER, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.CheckConstraint(
            "valid_until IS NULL OR valid_until >= valid_from",
            name="ck_classified_users_dates",
        ),
    )
    op.create_index("ix_classified_users_user_id", "classified_users", ["user_id"])
    # One classification in force per person: the closed ones stay as history.
    op.create_index(
        "uq_classified_users_open",
        "classified_users",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_table(
        "seller_delegations",
        sa.Column("id", _USER, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", _USER, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seller_code", sa.String(20), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(300)),
        *_audit_columns(),
        sa.Column("ended_at", _WHEN),
        sa.Column(
            "ended_by_id", _USER, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.CheckConstraint("valid_until >= valid_from", name="ck_seller_delegations_dates"),
    )
    op.create_index("ix_seller_delegations_user_id", "seller_delegations", ["user_id"])
    op.create_index("ix_seller_delegations_seller_code", "seller_delegations", ["seller_code"])
    op.add_column(
        "quotations",
        sa.Column("delegated_seller_codes", postgresql.ARRAY(sa.String(20)), nullable=True),
    )
    op.bulk_insert(
        classifications,
        [
            {
                "id": seed_id,
                "key": key,
                "name": name,
                "description": description,
                "access_level": level,
                "is_active": True,
            }
            for seed_id, key, name, description, level in _SEEDS
        ],
    )


def downgrade() -> None:
    """Drop the quotations' delegated codes and the three tables."""

    op.drop_column("quotations", "delegated_seller_codes")
    op.drop_index("ix_seller_delegations_seller_code", table_name="seller_delegations")
    op.drop_index("ix_seller_delegations_user_id", table_name="seller_delegations")
    op.drop_table("seller_delegations")
    op.drop_index("uq_classified_users_open", table_name="classified_users")
    op.drop_index("ix_classified_users_user_id", table_name="classified_users")
    op.drop_table("classified_users")
    op.drop_table("user_classifications")
