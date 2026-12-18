"""Automatic reasons of Nivel de servicio and Nivel de servicio de proveedores (2026-12-18).

- ``service_level_line_reasons.automatic``: the reason was given by the rules, and every run
  works it out again. The reasons «PROMOCIONAL» the job gave since 2026-12-07 (``assigned_by``
  «Automático: …») are marked so.
- ``service_level_supply_types`` / ``service_level_supply_runs``: MTS or MTO of each product
  with sales in a C.O., and each calculation.
- ``supplier_sl_line_marks.shortage_automatic``: the shortage reason «AGOTADO» the job gives.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0134_service_level_auto_reasons"
down_revision: str | Sequence[str] | None = "0133_margin_rules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    """The automatic marks and the MTS / MTO tables."""

    op.add_column(
        "service_level_line_reasons",
        sa.Column("automatic", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.execute(
        "UPDATE service_level_line_reasons SET automatic = true "
        "WHERE assigned_by LIKE 'Automático%'"
    )
    op.add_column(
        "supplier_sl_line_marks",
        sa.Column(
            "shortage_automatic", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.create_table(
        "service_level_supply_types",
        sa.Column("co", sa.String(20), primary_key=True),
        sa.Column("sku", sa.Text(), primary_key=True),
        sa.Column("supply_type", sa.String(3), nullable=False),
        sa.Column("months_with_sales", sa.SmallInteger(), nullable=False),
        sa.Column("by_description", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "supply_type IN ('MTS','MTO')", name="ck_service_level_supply_types_supply_type"
        ),
    )
    op.create_table(
        "service_level_supply_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("computed_at", _TS, nullable=False),
        sa.Column("computed_by", sa.String(320)),
        sa.Column("counts", postgresql.JSONB(), nullable=False),
    )
    op.create_index(
        "ix_service_level_supply_runs_computed_at", "service_level_supply_runs", ["computed_at"]
    )


def downgrade() -> None:
    """Drop them; the reasons the rules gave stay as plain reasons."""

    op.drop_index("ix_service_level_supply_runs_computed_at", "service_level_supply_runs")
    op.drop_table("service_level_supply_runs")
    op.drop_table("service_level_supply_types")
    op.drop_column("supplier_sl_line_marks", "shortage_automatic")
    op.drop_column("service_level_line_reasons", "automatic")
