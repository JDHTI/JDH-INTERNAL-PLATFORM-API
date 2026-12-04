"""Comercial's roles for the products master permissions (2026-12-04).

The products master of Maestros showed every Comercial user the increase history with its
costs. Its views and the margins now have their own permissions (``productos-margenes``,
``productos-alzas``, ``productos-analisis-alzas``, ``productos-lotes-alzas``), on by default in
BI, Abastecimiento and Comercial. In Comercial only Directors and Coordinators see them:

- **Asesor comercial**: its ``*:manage`` gives it every module switched on in the area, the
  four new keys included (``comercial-director`` is not: it counts only granted by name). It
  becomes the modules it uses, explicitly, with the same action:
  ``cotizador``, ``actualizacion-listas``, ``apoyos``, ``solicitudes-apoyos``,
  ``presupuesto-comercial`` and ``rutas-formacion`` with ``manage``, and ``maestros`` with
  ``read`` (the catalog only).
- **Director** and **Coordinador**: ``read`` on the four new keys.

Each change is a ``role_permissions_set`` event of the permissions audit, with what the role
had and what it has. A role that is missing, or no longer as it was, is left alone. The
downgrade puts back what each role had.
"""

import json
from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0108_comercial_role_grants"
down_revision: str | Sequence[str] | None = "0107_supplier_service_level"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AREA = "comercial"
ADVISOR = "Asesor comercial"
ADVISOR_BEFORE = {"*": "manage"}
ADVISOR_AFTER = {
    "cotizador": "manage",
    "actualizacion-listas": "manage",
    "apoyos": "manage",
    "solicitudes-apoyos": "manage",
    "presupuesto-comercial": "manage",
    "rutas-formacion": "manage",
    "maestros": "read",
}
NEW_KEYS = (
    "productos-margenes",
    "productos-alzas",
    "productos-analisis-alzas",
    "productos-lotes-alzas",
)
READERS = ("Director", "Coordinador")
NOTE = "Migración 0108: permisos del maestro de productos (2026-12-04)"


def _role(bind, name: str):
    return bind.execute(
        sa.text(
            "select r.id, r.area_id from area_roles r join areas a on a.id = r.area_id"
            " where a.slug = :area and r.name = :name"
        ),
        {"area": AREA, "name": name},
    ).first()


def _grants(bind, role_id) -> dict[str, str]:
    rows = bind.execute(
        sa.text("select module, action from area_role_permissions where role_id = :role"),
        {"role": role_id},
    )
    return {module: action for module, action in rows}


def _set(bind, role, before: dict[str, str], after: dict[str, str], name: str) -> None:
    bind.execute(
        sa.text("delete from area_role_permissions where role_id = :role"), {"role": role.id}
    )
    for module, action in after.items():
        bind.execute(
            sa.text(
                "insert into area_role_permissions (id, role_id, module, action)"
                " values (:id, :role, :module, :action)"
            ),
            {"id": uuid4(), "role": role.id, "module": module, "action": action},
        )
    bind.execute(
        sa.text(
            "insert into permission_events (id, action, area_id, role_id, detail)"
            " values (:id, 'role_permissions_set', :area, :role, cast(:detail as jsonb))"
        ),
        {
            "id": uuid4(),
            "area": role.area_id,
            "role": role.id,
            "detail": json.dumps({"role": name, "before": before, "after": after, "note": NOTE}),
        },
    )


def upgrade() -> None:
    bind = op.get_bind()
    advisor = _role(bind, ADVISOR)
    if advisor is not None:
        before = _grants(bind, advisor.id)
        if before == ADVISOR_BEFORE:
            _set(bind, advisor, before, dict(ADVISOR_AFTER), ADVISOR)
    for name in READERS:
        role = _role(bind, name)
        if role is None:
            continue
        before = _grants(bind, role.id)
        if before.get("*") is not None:
            continue  # a wildcard already covers the new keys
        after = {**before, **{key: before.get(key, "read") for key in NEW_KEYS}}
        if after != before:
            _set(bind, role, before, after, name)


def downgrade() -> None:
    bind = op.get_bind()
    advisor = _role(bind, ADVISOR)
    if advisor is not None:
        before = _grants(bind, advisor.id)
        if before == ADVISOR_AFTER:
            _set(bind, advisor, before, dict(ADVISOR_BEFORE), ADVISOR)
    for name in READERS:
        role = _role(bind, name)
        if role is None:
            continue
        before = _grants(bind, role.id)
        after = {module: action for module, action in before.items() if module not in NEW_KEYS}
        if after != before:
            _set(bind, role, before, after, name)
