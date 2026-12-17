"""Ajuste de márgenes (2026-12-17): margins by supplier and exceptions.

``supplier_margins`` keeps one margin per channel and commercial supplier, and
``margin_exceptions`` the rules that replace it by SKU, group, subcategory or category. The
engine writes each product's margins into its own columns, with the rule behind each one in
``products.margin_rules``. ``margin_rule_changes`` is their history.

Nothing is written until BI turns the rules on (``margin_rule_state``), and the margins in force
are copied to ``product_margins_before_0133``: the before/after for BI, and the downgrade puts
them back.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0133_margin_rules"
down_revision: str | Sequence[str] | None = "0132_budget_collection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MARGIN = sa.Numeric(8, 6)
_WHEN = sa.DateTime(timezone=True)


def upgrade() -> None:
    """The margin rule tables and the rule column of the products."""

    op.create_table(
        "supplier_margins",
        sa.Column("supplier_code", sa.String(20), primary_key=True),
        sa.Column("supplier_name", sa.String(200)),
        sa.Column("margin_food", _MARGIN),
        sa.Column("margin_wholesale", _MARGIN),
        sa.Column("margin_mass_food", _MARGIN),
        sa.Column("margin_market", _MARGIN),
        sa.Column("note", sa.Text()),
        sa.Column("updated_by", sa.String(320), nullable=False),
        sa.Column("updated_at", _WHEN, nullable=False),
    )
    op.create_table(
        "margin_exceptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("supplier_code", sa.String(20)),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("value_key", sa.Text(), nullable=False),
        sa.Column("channel", sa.String(20)),
        sa.Column("margin", _MARGIN, nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(320), nullable=False),
        sa.Column("created_at", _WHEN, nullable=False),
        sa.Column("updated_by", sa.String(320), nullable=False),
        sa.Column("updated_at", _WHEN, nullable=False),
        sa.CheckConstraint(
            "scope IN ('sku', 'grupo', 'subcategoria', 'categoria')",
            name="ck_margin_exceptions_scope",
        ),
        sa.CheckConstraint(
            "channel IS NULL OR channel IN ('food', 'mayoristas', 'masivo_food')",
            name="ck_margin_exceptions_channel",
        ),
        sa.CheckConstraint("margin > 0 AND margin < 1", name="ck_margin_exceptions_margin"),
        sa.CheckConstraint(
            "scope <> 'sku' OR supplier_code IS NOT NULL",
            name="ck_margin_exceptions_sku_supplier",
        ),
    )
    op.create_index(
        "uq_margin_exceptions_active",
        "margin_exceptions",
        [
            sa.text("coalesce(supplier_code, '')"),
            "scope",
            "value_key",
            sa.text("coalesce(channel, '')"),
        ],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_table(
        "margin_rule_changes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entity", sa.String(20), nullable=False),
        sa.Column("ref", sa.String(60), nullable=False),
        sa.Column("before", postgresql.JSONB()),
        sa.Column("after", postgresql.JSONB()),
        sa.Column("actor", sa.String(320), nullable=False),
        sa.Column("at", _WHEN, nullable=False),
    )
    op.create_index("ix_margin_rule_changes_at", "margin_rule_changes", ["at"])
    # Off until BI loads the suppliers and turns it on: no product margin is written before.
    op.create_table(
        "margin_rule_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("is_live", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(320), nullable=False),
        sa.Column("updated_at", _WHEN, nullable=False),
    )
    op.add_column("products", sa.Column("margin_rules", postgresql.JSONB(), nullable=True))
    # The margins in force before the rules, to compare (before/after for BI) and to restore.
    op.execute(
        "CREATE TABLE product_margins_before_0133 AS "
        "SELECT sku, margin_list, margin_wholesale, margin_mass_food, margin_market, "
        "margin_source, margin_updated_by, margin_updated_at, now() AS copied_at FROM products"
    )
    op.execute("ALTER TABLE product_margins_before_0133 ADD PRIMARY KEY (sku)")


def downgrade() -> None:
    """Drop the margin rules and put back the margins in force before them."""

    op.execute(
        "UPDATE products p SET margin_list = b.margin_list, "
        "margin_wholesale = b.margin_wholesale, margin_mass_food = b.margin_mass_food, "
        "margin_market = b.margin_market, margin_source = b.margin_source, "
        "margin_updated_by = b.margin_updated_by, margin_updated_at = b.margin_updated_at "
        "FROM product_margins_before_0133 b WHERE b.sku = p.sku"
    )
    op.execute("DROP TABLE product_margins_before_0133")
    op.drop_table("margin_rule_state")
    op.drop_column("products", "margin_rules")
    op.drop_index("ix_margin_rule_changes_at", table_name="margin_rule_changes")
    op.drop_table("margin_rule_changes")
    op.drop_index("uq_margin_exceptions_active", table_name="margin_exceptions")
    op.drop_table("margin_exceptions")
    op.drop_table("supplier_margins")
