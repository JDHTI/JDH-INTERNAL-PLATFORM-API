"""Comercial's advisors see the products' general margins (2026-12-15).

Migration 0108 gave ``productos-margenes`` only to Comercial's Director and Coordinador; the
«Asesor comercial» kept ``maestros: read``, the catalog without margins. The user decided on
2026-12-15 that the advisor sees the general margins of each product in Maestros › Productos,
knowing that a margin and the list price let a person work out the cost. Nothing else
changes: the advisor still has none of the increase views (which 0123 also takes out of
Comercial).

The change is a ``role_permissions_set`` event of the permissions audit, as in 0108. A role
that is missing, holds a wildcard or already has the key is left alone. The downgrade takes
the key back off.
"""

import json
from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0124_advisor_product_margins"
down_revision: str | Sequence[str] | None = "0123_commercial_price_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AREA = "comercial"
ADVISOR = "Asesor comercial"
KEY = "productos-margenes"
NOTE = "Migración 0124: márgenes de productos para el asesor comercial (2026-12-15)"


def _role(bind):
    return bind.execute(
        sa.text(
            "select r.id, r.area_id from area_roles r join areas a on a.id = r.area_id"
            " where a.slug = :area and r.name = :name"
        ),
        {"area": AREA, "name": ADVISOR},
    ).first()


def _grants(bind, role_id) -> dict[str, str]:
    rows = bind.execute(
        sa.text("select module, action from area_role_permissions where role_id = :role"),
        {"role": role_id},
    )
    return {module: action for module, action in rows}


def _audit(bind, role, before: dict[str, str], after: dict[str, str]) -> None:
    bind.execute(
        sa.text(
            "insert into permission_events (id, action, area_id, role_id, detail)"
            " values (:id, 'role_permissions_set', :area, :role, cast(:detail as jsonb))"
        ),
        {
            "id": uuid4(),
            "area": role.area_id,
            "role": role.id,
            "detail": json.dumps({"role": ADVISOR, "before": before, "after": after, "note": NOTE}),
        },
    )


def upgrade() -> None:
    bind = op.get_bind()
    role = _role(bind)
    if role is None:
        return
    before = _grants(bind, role.id)
    if "*" in before or KEY in before:
        return  # a wildcard already covers it, or the role has it
    bind.execute(
        sa.text(
            "insert into area_role_permissions (id, role_id, module, action)"
            " values (:id, :role, :module, 'read')"
        ),
        {"id": uuid4(), "role": role.id, "module": KEY},
    )
    _audit(bind, role, before, {**before, KEY: "read"})


def downgrade() -> None:
    bind = op.get_bind()
    role = _role(bind)
    if role is None:
        return
    before = _grants(bind, role.id)
    if before.get(KEY) != "read":
        return
    bind.execute(
        sa.text("delete from area_role_permissions where role_id = :role and module = :module"),
        {"role": role.id, "module": KEY},
    )
    _audit(
        bind, role, before, {module: action for module, action in before.items() if module != KEY}
    )
