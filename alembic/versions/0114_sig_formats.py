"""Formatos del SIG (SST, 2026-12-10): the inspection sheets of P.26, filled from the phone.

- ``sig_formats``: each format of the SIG (P.26.F.01 ...) and where the menu shows it
  (process P.26 «Gestión de inspecciones», category «Inspecciones», short name).
- ``sig_format_versions``: each published version with its form (the JSON of
  ``app/modules/sig_formats/definitions``) and, once loaded, its original Excel in the
  document manager. A definition file never changes: a new version of the SIG is a new file and
  a new migration that turns it current.
- ``sig_inspections``: each inspection, numbered per format, with who registered it and when;
  never edited, only voided. ``sig_inspection_files``: its documents in the document manager.
- ``sig_inspection_imports``: each historical workbook read into inspections.
- Area ``sst`` (Seguridad y Salud en el Trabajo) when it does not exist, with its leader
  (everything) and «Inspector» (registers inspections).
"""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0114_sig_formats"
down_revision: str | Sequence[str] | None = "0113_master_refreshes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AREA = "sst"
ROLES = (
    ("Líder de área", True, ("*",)),
    ("Inspector", False, ("formatos",)),
)
DEFINITIONS = (
    Path(__file__).resolve().parents[2] / "app" / "modules" / "sig_formats" / "definitions"
)
PROCESS = ("P.26", "Gestión de inspecciones")
CATEGORY = ("inspecciones", "Inspecciones")
# Code, slug, name, short name, icon (lucide), current version.
FORMATS = (
    ("P.26.F.01", "extintores", "Inspección extintores", "Extintores", "FireExtinguisher", "03"),
    (
        "P.26.F.02",
        "botiquin-camilla",
        "Inspección botiquín y camilla",
        "Botiquín y camilla",
        "BriefcaseMedical",
        "02",
    ),
    (
        "P.26.F.03",
        "epp",
        "Inspección elementos de protección personal (EPP)",
        "EPP",
        "HardHat",
        "03",
    ),
    (
        "P.26.F.04",
        "instalaciones-equipos",
        "Inspección estado instalaciones y equipos",
        "Instalaciones y equipos",
        "Building2",
        "02",
    ),
    (
        "P.26.F.05",
        "preoperacional-montacargas",
        "Inspección preoperacional elevador / montacargas",
        "Preoperacional montacargas",
        "Forklift",
        "3",
    ),
    (
        "P.26.F.06",
        "seguridad-general",
        "Inspección seguridad general",
        "Seguridad general",
        "ShieldCheck",
        "02",
    ),
    (
        "P.26.F.07",
        "techos-estructura",
        "Inspección techos y estructura",
        "Techos y estructura",
        "House",
        "02",
    ),
)

_TS = sa.DateTime(timezone=True)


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
            "updated_at) VALUES (:id, :tenant, 'Seguridad y Salud en el Trabajo', :slug, "
            ":remit, 'HardHat', (SELECT coalesce(max(sort_order), 0) + 1 FROM areas), now(), "
            "now())"
        ),
        {
            "id": area,
            "tenant": tenant,
            "slug": AREA,
            "remit": "SG-SST: inspecciones del SIG, COPASST y prevención de riesgos.",
        },
    )
    for name, is_leader, modules in ROLES:
        role = uuid4()
        bind.execute(
            sa.text(
                "INSERT INTO area_roles (id, area_id, name, is_leader, created_at, updated_at) "
                "VALUES (:id, :area, :name, :leader, now(), now())"
            ),
            {"id": role, "area": area, "name": name, "leader": is_leader},
        )
        for module in modules:
            bind.execute(
                sa.text(
                    "INSERT INTO area_role_permissions (id, role_id, module, action, created_at, "
                    "updated_at) VALUES (:id, :role, :module, 'manage', now(), now())"
                ),
                {"id": uuid4(), "role": role, "module": module},
            )


def upgrade() -> None:
    formats = op.create_table(
        "sig_formats",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(30), nullable=False, unique=True),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("short_name", sa.String(80), nullable=False),
        sa.Column("process_code", sa.String(20), nullable=False),
        sa.Column("process_name", sa.String(150), nullable=False),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("category_label", sa.String(100), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("icon", sa.String(64)),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
    )
    versions = op.create_table(
        "sig_format_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "format_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_formats.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.String(10), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column(
            "template_document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
        ),
        sa.Column("template_filename", sa.String(255)),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("format_id", "version", name="uq_sig_format_versions"),
    )
    op.create_table(
        "sig_inspection_imports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "format_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_formats.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "format_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_format_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
        ),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("source_version", sa.String(30)),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("issues", postgresql.JSONB(), nullable=False),
        sa.Column("imported_by_email", sa.String(320), nullable=False),
        sa.Column("imported_by_name", sa.String(200)),
        sa.Column("created_at", _TS, nullable=False),
        sa.UniqueConstraint("format_id", "checksum", name="uq_sig_inspection_imports_checksum"),
    )
    op.create_table(
        "sig_inspections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "format_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_formats.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "format_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_format_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("format_code", sa.String(30), nullable=False),
        sa.Column("version", sa.String(10), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("inspected_on", sa.Date(), nullable=False),
        sa.Column("site", sa.String(150)),
        sa.Column("subject", sa.String(300)),
        sa.Column("inspector_name", sa.String(200), nullable=False),
        sa.Column("observations", sa.Text()),
        sa.Column("header", postgresql.JSONB(), nullable=False),
        sa.Column("answers", postgresql.JSONB(), nullable=False),
        sa.Column("ok_count", sa.Integer(), nullable=False),
        sa.Column("bad_count", sa.Integer(), nullable=False),
        sa.Column("na_count", sa.Integer(), nullable=False),
        sa.Column("score", sa.Numeric(5, 2)),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column(
            "import_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_inspection_imports.id", ondelete="SET NULL"),
        ),
        sa.Column("registered_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("registered_by_email", sa.String(320), nullable=False),
        sa.Column("registered_by_name", sa.String(200)),
        sa.Column("registered_at", _TS, nullable=False),
        sa.Column("voided_at", _TS),
        sa.Column("voided_by", sa.String(320)),
        sa.Column("void_reason", sa.String(500)),
        sa.UniqueConstraint("format_id", "number", name="uq_sig_inspections_number"),
    )
    op.create_index(
        "ix_sig_inspections_format_date", "sig_inspections", ["format_id", "inspected_on"]
    )
    op.create_index("ix_sig_inspections_inspected_on", "sig_inspections", ["inspected_on"])
    op.create_table(
        "sig_inspection_files",
        sa.Column(
            "inspection_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sig_inspections.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("uploaded_by", sa.String(320), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
    )

    format_rows, version_rows = [], []
    for order, (code, slug, name, short_name, icon, version) in enumerate(FORMATS, start=1):
        definition = json.loads(
            (DEFINITIONS / f"{code}_v{version}.json").read_text(encoding="utf-8")
        )
        format_id = uuid4()
        format_rows.append(
            {
                "id": format_id,
                "code": code,
                "slug": slug,
                "name": name,
                "short_name": short_name,
                "process_code": PROCESS[0],
                "process_name": PROCESS[1],
                "category": CATEGORY[0],
                "category_label": CATEGORY[1],
                "description": definition.get("instructions"),
                "icon": icon,
                "sort_order": order,
                "is_active": True,
            }
        )
        version_rows.append(
            {
                "id": uuid4(),
                "format_id": format_id,
                "version": version,
                "issued_on": date.fromisoformat(definition["issued_on"]),
                "definition": definition,
                "is_current": True,
            }
        )
    op.bulk_insert(formats, format_rows)
    op.bulk_insert(versions, version_rows)
    _area()


def downgrade() -> None:
    """The tables go; the SST area stays (it may have members and other modules). The files
    stay in the document manager."""

    op.drop_table("sig_inspection_files")
    op.drop_index("ix_sig_inspections_inspected_on", table_name="sig_inspections")
    op.drop_index("ix_sig_inspections_format_date", table_name="sig_inspections")
    op.drop_table("sig_inspections")
    op.drop_table("sig_inspection_imports")
    op.drop_table("sig_format_versions")
    op.drop_table("sig_formats")
