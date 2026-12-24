"""Formatos del SIG of the area Ambiental (2026-12-24).

- ``sig_formats.area_slug``: the area that owns each format; the ones of 0114 are SST's.
- ``sig_formats.is_exclusive``: only seen from its own area. Ambiental's are; SST's keep opening to
  another area where ``formatos`` is turned on (the forklift operators).
- Area ``ambiental`` when it does not exist, with its leader (everything) and «Inspector»
  (registers).
- Ambiental's formats with their current version, from ``app/modules/sig_formats/definitions``.
"""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0139_environmental_formats"
down_revision: str | Sequence[str] | None = "0138_collection_rule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AREA = "ambiental"
ROLES = (
    ("Líder de área", True, "*"),
    ("Inspector", False, "formatos"),
)
DEFINITIONS = (
    Path(__file__).resolve().parents[2] / "app" / "modules" / "sig_formats" / "definitions"
)
# Process (code, name) and menu category (key, label).
INSPECTIONS = ("P.26", "Gestión de inspecciones", "inspecciones", "Inspecciones")
WATER = ("P.31", "Monitoreo de cloro residual", "agua", "Agua")
CLEANING = (
    "P.32",
    "Gestión de limpieza y desinfección",
    "limpieza-desinfeccion",
    "Limpieza y desinfección",
)
PESTS = ("P.33", "Control preventivo de plagas", "control-plagas", "Control de plagas")
WASTE = ("P.34", "Gestión de residuos", "residuos", "Residuos")
PALLETS = (
    "P.35",
    "Limpieza de estibas y canastillas",
    "limpieza-desinfeccion",
    "Limpieza y desinfección",
)
# Code, slug, name, short name, icon (lucide), current version, process and category.
FORMATS: tuple[tuple[str, str, str, str, str, str, tuple[str, str, str, str]], ...] = (
    (
        "P.26.F.09",
        "inspeccion-ambiental",
        "Inspección ambiental",
        "Inspección ambiental",
        "Leaf",
        "01",
        INSPECTIONS,
    ),
    (
        "P.31.F.01",
        "cloro-residual",
        "Monitoreo cloro residual",
        "Cloro residual",
        "Droplets",
        "01",
        WATER,
    ),
    (
        "P.32.F.01",
        "limpieza-desinfeccion",
        "Verificación limpieza y desinfección general",
        "Limpieza general",
        "SprayCan",
        "02",
        CLEANING,
    ),
    (
        "P.32.F.02",
        "estado-banos",
        "Limpieza y desinfección, estado de baños",
        "Estado de baños",
        "Toilet",
        "02",
        CLEANING,
    ),
    (
        "P.33.F.01",
        "control-plagas",
        "Control preventivo de plagas",
        "Control de plagas",
        "Bug",
        "02",
        PESTS,
    ),
    (
        "P.34.F.01",
        "residuos-no-peligrosos",
        "Aforo residuos no peligrosos",
        "Residuos no peligrosos",
        "Recycle",
        "02",
        WASTE,
    ),
    (
        "P.34.F.02",
        "residuos-peligrosos",
        "Aforo residuos peligrosos",
        "Residuos peligrosos",
        "Biohazard",
        "02",
        WASTE,
    ),
    (
        "P.35.F.02",
        "estibas-canastillas",
        "Control limpieza de estibas y canastillas",
        "Estibas y canastillas",
        "Boxes",
        "02",
        PALLETS,
    ),
    (
        "P.34.F.03",
        "indicador-residuos",
        "Indicador aforo residuos diarios",
        "Indicador de residuos",
        "ChartPie",
        "01",
        WASTE,
    ),
)

_formats = sa.table(
    "sig_formats",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    *(
        sa.column(name, sa.String)
        for name in (
            "code",
            "slug",
            "name",
            "short_name",
            "process_code",
            "process_name",
            "category",
            "category_label",
            "description",
            "icon",
            "area_slug",
        )
    ),
    sa.column("sort_order", sa.Integer),
    sa.column("is_active", sa.Boolean),
    sa.column("is_exclusive", sa.Boolean),
)
_versions = sa.table(
    "sig_format_versions",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("format_id", postgresql.UUID(as_uuid=True)),
    sa.column("version", sa.String),
    sa.column("issued_on", sa.Date),
    sa.column("definition", postgresql.JSONB),
    sa.column("is_current", sa.Boolean),
)


def _area() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM areas WHERE slug = :slug"), {"slug": AREA}).first():
        return
    tenant = bind.execute(
        sa.text("SELECT tenant_id FROM areas ORDER BY created_at LIMIT 1")
    ).scalar()
    if tenant is None:
        return  # an empty database: the area is created from the administration
    area = uuid4()
    bind.execute(
        sa.text(
            "INSERT INTO areas (id, tenant_id, name, slug, remit, icon, sort_order, created_at, "
            "updated_at) VALUES (:id, :tenant, 'Ambiental', :slug, :remit, 'Leaf', "
            "(SELECT coalesce(max(sort_order), 0) + 1 FROM areas), now(), now())"
        ),
        {
            "id": area,
            "tenant": tenant,
            "slug": AREA,
            "remit": "Gestión ambiental: residuos, agua, limpieza y control de plagas.",
        },
    )
    for name, is_leader, module in ROLES:
        role = uuid4()
        bind.execute(
            sa.text(
                "INSERT INTO area_roles (id, area_id, name, is_leader, created_at, updated_at) "
                "VALUES (:id, :area, :name, :leader, now(), now())"
            ),
            {"id": role, "area": area, "name": name, "leader": is_leader},
        )
        bind.execute(
            sa.text(
                "INSERT INTO area_role_permissions (id, role_id, module, action, created_at, "
                "updated_at) VALUES (:id, :role, :module, 'manage', now(), now())"
            ),
            {"id": uuid4(), "role": role, "module": module},
        )


def _seed() -> None:
    formats, versions = [], []
    for order, (code, slug, name, short_name, icon, version, place) in enumerate(FORMATS, start=1):
        path = DEFINITIONS / f"{code}_v{version}.json"
        definition = json.loads(path.read_text(encoding="utf-8"))
        format_id = uuid4()
        formats.append(
            {
                "id": format_id,
                "code": code,
                "slug": slug,
                "name": name,
                "short_name": short_name,
                "process_code": place[0],
                "process_name": place[1],
                "category": place[2],
                "category_label": place[3],
                "description": definition["instructions"],
                "icon": icon,
                "area_slug": AREA,
                "sort_order": order,
                "is_active": True,
                "is_exclusive": True,
            }
        )
        versions.append(
            {
                "id": uuid4(),
                "format_id": format_id,
                "version": version,
                "issued_on": date.fromisoformat(definition["issued_on"]),
                "definition": definition,
                "is_current": True,
            }
        )
    op.bulk_insert(_formats, formats)
    op.bulk_insert(_versions, versions)


def upgrade() -> None:
    op.add_column(
        "sig_formats", sa.Column("area_slug", sa.String(50), server_default="sst", nullable=False)
    )
    op.add_column(
        "sig_formats",
        sa.Column("is_exclusive", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # The defaults only fill the rows of 0114: a new format says its area.
    op.alter_column("sig_formats", "area_slug", server_default=None)
    op.alter_column("sig_formats", "is_exclusive", server_default=None)
    _seed()
    _area()


def downgrade() -> None:
    """Ambiental's formats go with what was registered on them; the area stays (it may have
    members and other modules) and the files stay in its document manager."""

    owned = f"(SELECT id FROM sig_formats WHERE area_slug = '{AREA}')"
    op.execute(f"DELETE FROM sig_inspections WHERE format_id IN {owned}")
    op.execute(f"DELETE FROM sig_inspection_imports WHERE format_id IN {owned}")
    op.execute(f"DELETE FROM sig_formats WHERE area_slug = '{AREA}'")
    op.drop_column("sig_formats", "is_exclusive")
    op.drop_column("sig_formats", "area_slug")
