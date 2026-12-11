"""The % Margen Garantizado's value is its guaranteed optimal margin (2026-12-10).

One «Valor apoyo» column for every type: in a % Margen Garantizado (``precio_neto``) it is
the guaranteed optimal margin, kept equal to ``target_margin_pct`` by the service. This copies
it into ``supplier_value`` for the supports already stored, so the listings, filters and the
download with data show it there. The pricing never read ``supplier_value`` in this type, so
no figure changes. The supplier's minimum margin becomes optional: without it, the general
«Mínimo apoyado por proveedor» of the Ajuste de criterios (``cost_parameters``, 13 % until BI
sets one; a parameter without a row takes its default, so nothing is inserted here).

Downgrade leaves the values: ``supplier_value`` was unused in this type before.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0117_guaranteed_margin_value"
down_revision: str | Sequence[str] | None = "0116_coordinator_quoter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE supplier_supports SET supplier_value = target_margin_pct "
        "WHERE calc_method = 'precio_neto' AND target_margin_pct IS NOT NULL "
        "AND supplier_value IS DISTINCT FROM target_margin_pct"
    )


def downgrade() -> None:
    pass
