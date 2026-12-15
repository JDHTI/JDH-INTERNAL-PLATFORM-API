"""Comercial leaves the increase costs for «Cambios de precio» (2026-12-15).

The three views of the products master with the increase costs (``productos-alzas``,
``productos-analisis-alzas``, ``productos-lotes-alzas``) are now for BI and Abastecimiento
only; the catalog excludes them from Comercial. Its directors and coordinators get the new
read-only view without costs (``productos-cambios-precio``). In the database:

1. Every role of area ``comercial`` with a grant on ``productos-alzas`` gets ``read`` on
   ``productos-cambios-precio`` (unless it already has a grant on it).
2. The grants of Comercial's roles on the three cost keys are deleted.
3. The rows of ``area_modules`` of Comercial for the three cost keys are deleted.

Each step is plain SQL that does nothing when the area, its roles or the rows are missing.

The downgrade deletes the ``productos-cambios-precio`` grants of Comercial's roles. The
deleted cost grants and module rows cannot be restored: give them back from the permissions
panel if needed (the catalog no longer lets Comercial have those modules anyway).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0123_commercial_price_changes"
down_revision: str | Sequence[str] | None = "0122_settlement_suppliers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AREA = "comercial"
NEW_KEY = "productos-cambios-precio"
COST_KEYS = ("productos-alzas", "productos-analisis-alzas", "productos-lotes-alzas")

_COMERCIAL_ROLES = (
    "select r.id from area_roles r join areas a on a.id = r.area_id where a.slug = :area"
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "insert into area_role_permissions (id, role_id, module, action)"
            " select gen_random_uuid(), p.role_id, cast(:new_key as varchar), 'read'"
            " from area_role_permissions p"
            f" where p.module = :history and p.role_id in ({_COMERCIAL_ROLES})"
            " and not exists (select 1 from area_role_permissions q"
            " where q.role_id = p.role_id and q.module = :new_key)"
        ),
        {"area": AREA, "new_key": NEW_KEY, "history": COST_KEYS[0]},
    )
    bind.execute(
        sa.text(
            "delete from area_role_permissions"
            f" where module in :keys and role_id in ({_COMERCIAL_ROLES})"
        ).bindparams(sa.bindparam("keys", expanding=True)),
        {"area": AREA, "keys": list(COST_KEYS)},
    )
    bind.execute(
        sa.text(
            "delete from area_modules where module in :keys"
            " and area_id in (select id from areas where slug = :area)"
        ).bindparams(sa.bindparam("keys", expanding=True)),
        {"area": AREA, "keys": list(COST_KEYS)},
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "delete from area_role_permissions"
            f" where module = :new_key and role_id in ({_COMERCIAL_ROLES})"
        ),
        {"area": AREA, "new_key": NEW_KEY},
    )
