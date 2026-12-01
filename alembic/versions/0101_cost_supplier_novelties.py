"""Costos (Abastecimiento): the supplier novelties of the returned «MAESTRA» (2026-11-30).

``cost_supplier_novelties`` keeps, apart from the increase requests, the references a supplier
sent that are not its active products in SIESA (the references JDH decoded) and the rows it
marked in «OBSERVACIONES» (``DESCONTINUADO`` …): what Comercial is told and the ordering and
e-commerce platforms read. One row per supplier, reference and kind.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0101_cost_supplier_novelties"
down_revision: str | Sequence[str] | None = "0100_service_level_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "cost_supplier_novelties",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("supplier_code", sa.Text(), nullable=False),
        sa.Column("supplier_name", sa.Text()),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("observation", sa.Text()),
        sa.Column("item_state", sa.String(40)),
        sa.Column(
            "request_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cost_increase_requests.id", ondelete="SET NULL"),
        ),
        sa.Column("file_name", sa.Text()),
        sa.Column("row_number", sa.Integer()),
        sa.Column("first_reported_on", sa.Date(), nullable=False),
        sa.Column("last_reported_on", sa.Date(), nullable=False),
        sa.Column("times_reported", sa.Integer(), nullable=False),
        sa.Column("reported_by", sa.String(320), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("updated_at", _TS, nullable=False),
        sa.UniqueConstraint(
            "supplier_code", "sku", "kind", name="uq_cost_supplier_novelties_supplier_sku_kind"
        ),
        sa.CheckConstraint(
            "kind IN ('referencia_inactiva','novedad_proveedor')",
            name="ck_cost_supplier_novelties_kind",
        ),
    )
    op.create_index("ix_cost_supplier_novelties_sku", "cost_supplier_novelties", ["sku"])
    op.create_index(
        "ix_cost_supplier_novelties_last_reported_on",
        "cost_supplier_novelties",
        ["last_reported_on"],
    )
    op.create_index(
        "ix_cost_supplier_novelties_request_id", "cost_supplier_novelties", ["request_id"]
    )


def downgrade() -> None:
    op.drop_table("cost_supplier_novelties")
