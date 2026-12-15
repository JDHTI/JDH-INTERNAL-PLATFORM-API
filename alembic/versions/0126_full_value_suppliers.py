"""Suppliers that settle at full value: Familia and Kimberly only (BI, 2026-12-15).

- Unilever (399, 1111, 1126) leaves ``supplier_settlement_rules``: its supports now count for
  what reached the customer, by price (order validator).
- Kimberly is COLPAPEL TISSUE (1098) in the commercial master: it joins Familia (233).

Each change is written to ``cost_settings_changes`` as the Ajuste de criterios screen does, so
the history shows it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0126_full_value_suppliers"
down_revision: str | Sequence[str] | None = "0125_badly_set_discount_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTOR = "migracion 0126"
ENTITY = "liquidacion_proveedor"
UNILEVER = ("399", "1111", "1126")
KIMBERLY = "1098"
NOTE = "Liquida el apoyo completo (BI, 2026-12-15)"


def _log_removed(codes: Sequence[str], note: str) -> None:
    op.execute(
        sa.text(
            "INSERT INTO cost_settings_changes (id, entity, ref, before, after, note, actor, at) "
            "SELECT gen_random_uuid(), :entity, supplier_code, "
            "jsonb_build_object('supplier_code', supplier_code, 'supplier_name', supplier_name, "
            "'note', note), NULL, :note, :actor, now() "
            "FROM supplier_settlement_rules WHERE supplier_code IN :codes"
        ).bindparams(
            sa.bindparam("codes", value=tuple(codes), expanding=True),
            entity=ENTITY,
            note=note,
            actor=ACTOR,
        )
    )
    op.execute(
        sa.text("DELETE FROM supplier_settlement_rules WHERE supplier_code IN :codes").bindparams(
            sa.bindparam("codes", value=tuple(codes), expanding=True)
        )
    )


def _add(codes: Sequence[str], note: str) -> None:
    op.execute(
        sa.text(
            "INSERT INTO supplier_settlement_rules "
            "(supplier_code, supplier_name, note, created_by, created_at) "
            "SELECT code, left(name, 200), :note, :actor, now() FROM commercial_suppliers "
            "WHERE code IN :codes ON CONFLICT (supplier_code) DO NOTHING"
        ).bindparams(
            sa.bindparam("codes", value=tuple(codes), expanding=True), note=note, actor=ACTOR
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO cost_settings_changes (id, entity, ref, before, after, note, actor, at) "
            "SELECT gen_random_uuid(), :entity, supplier_code, NULL, "
            "jsonb_build_object('supplier_code', supplier_code, 'supplier_name', supplier_name, "
            "'note', note), :note, :actor, now() "
            "FROM supplier_settlement_rules WHERE supplier_code IN :codes AND created_by = :actor"
        ).bindparams(
            sa.bindparam("codes", value=tuple(codes), expanding=True),
            entity=ENTITY,
            note=note,
            actor=ACTOR,
        )
    )


def upgrade() -> None:
    """Unilever out, Kimberly in."""

    _log_removed(UNILEVER, "Unilever liquida por lo que recibe el cliente (BI, 2026-12-15)")
    _add((KIMBERLY,), NOTE)


def downgrade() -> None:
    """Back to Unilever and Familia, without Kimberly."""

    _log_removed((KIMBERLY,), "Reversión de la migración 0126")
    _add(UNILEVER, "Liquida el apoyo completo (BI, 2026-12-14)")
