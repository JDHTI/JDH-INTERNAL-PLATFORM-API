"""Training routes by area and role (Rutas de formación, 2026-11-30).

- ``training_routes``: a route with its owner area (the general route has none), its audience
  (``training_route_areas``), its sections (``training_sections``, seen by everyone in the
  audience or by the area roles of ``training_section_roles``) and their steps
  (``training_steps``: a document of the owner area, a link or a SIG module). A step may have a
  multiple choice quiz (``training_questions``).
- ``training_attendance`` (once per person and step) and ``training_attempts`` (every graded
  attempt) are the record of each person.
- Seed: the general route ``induccion-general``, published, with the SIG section and its three
  modules; and the three routes of the matrix as unpublished shells with their sections and no
  roles: Abastecimiento y Logística, Comercial y Call Center, and Administrativa, Financiera y
  TI. A shell whose owner area does not exist is skipped, as is an audience area that does not.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0098_training_routes"
down_revision: str | Sequence[str] | None = "0097_order_validation_inventory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)
_TZ = sa.DateTime(timezone=True)

_GENERAL = (
    "induccion-general",
    "Inducción general",
    "El Sistema Integrado de Gestión: lo primero que lee toda persona de JDH, antes de la ruta "
    "de su área.",
)
_SIG_SECTION = "Sistema Integrado de Gestión"
_SIG_STEPS = (
    ("cultura", "Cultura, valores y propósito"),
    ("gestion", "Sistema Integrado de Gestión"),
    ("sst-cumplimiento", "SST y cumplimiento normativo"),
)

# slug, title, owner area, audience (the owner included), sections (title, for everyone).
_SHELLS = (
    (
        "abastecimiento-logistica",
        "Abastecimiento y Logística",
        "abastecimiento",
        ("abastecimiento",),
        (
            ("Políticas del área", True),
            ("Almacenamiento", False),
            ("Distribución", False),
            ("Abastecimiento", False),
        ),
    ),
    (
        "comercial-call-center",
        "Comercial y Call Center",
        "comercial",
        ("comercial", "call-center"),
        (("Políticas comerciales", True), ("Especialistas comerciales", False)),
    ),
    (
        "administrativa-financiera-ti",
        "Administrativa, Financiera y TI",
        "ti",
        ("ti", "contabilidad", "tesoreria", "cartera"),
        (
            ("Políticas contables", True),
            ("Compras administrativas", True),
            ("Mesas de ayuda", True),
            ("Ciberseguridad", True),
        ),
    ),
)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", _TZ, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TZ, server_default=sa.func.now(), nullable=False),
    ]


def _create_tables() -> None:
    op.create_table(
        "training_routes",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("slug", sa.String(120), nullable=False, unique=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("owner_area_id", _UUID, sa.ForeignKey("areas.id", ondelete="RESTRICT")),
        sa.Column("is_general", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("published", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", sa.String(320)),
        *_timestamps(),
        sa.CheckConstraint(
            "is_general = (owner_area_id IS NULL)", name="ck_training_routes_general_owner"
        ),
    )
    op.create_index(
        "uq_training_routes_one_general",
        "training_routes",
        ["is_general"],
        unique=True,
        postgresql_where=sa.text("is_general"),
    )
    op.create_index("ix_training_routes_owner_area_id", "training_routes", ["owner_area_id"])

    op.create_table(
        "training_route_areas",
        sa.Column(
            "route_id",
            _UUID,
            sa.ForeignKey("training_routes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "area_id", _UUID, sa.ForeignKey("areas.id", ondelete="CASCADE"), primary_key=True
        ),
    )
    op.create_index("ix_training_route_areas_area_id", "training_route_areas", ["area_id"])

    op.create_table(
        "training_sections",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "route_id",
            _UUID,
            sa.ForeignKey("training_routes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("for_everyone", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        *_timestamps(),
    )
    op.create_index(
        "ix_training_sections_route_position", "training_sections", ["route_id", "position"]
    )

    op.create_table(
        "training_section_roles",
        sa.Column(
            "section_id",
            _UUID,
            sa.ForeignKey("training_sections.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "role_id", _UUID, sa.ForeignKey("area_roles.id", ondelete="CASCADE"), primary_key=True
        ),
    )
    op.create_index("ix_training_section_roles_role_id", "training_section_roles", ["role_id"])

    op.create_table(
        "training_steps",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "section_id",
            _UUID,
            sa.ForeignKey("training_sections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("document_id", _UUID, sa.ForeignKey("documents.id", ondelete="RESTRICT")),
        sa.Column("url", sa.String(2000)),
        sa.Column("sig_modulo", sa.String(40)),
        sa.Column("passing_score", sa.SmallInteger()),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('documento', 'enlace', 'sig')", name="ck_training_steps_kind"),
        sa.CheckConstraint(
            "(kind = 'documento' AND document_id IS NOT NULL AND url IS NULL "
            "AND sig_modulo IS NULL) OR "
            "(kind = 'enlace' AND url IS NOT NULL AND document_id IS NULL "
            "AND sig_modulo IS NULL) OR "
            "(kind = 'sig' AND sig_modulo IS NOT NULL AND document_id IS NULL AND url IS NULL)",
            name="ck_training_steps_target",
        ),
        sa.CheckConstraint(
            "sig_modulo IS NULL OR sig_modulo IN ('cultura', 'gestion', 'sst-cumplimiento')",
            name="ck_training_steps_sig_modulo",
        ),
        sa.CheckConstraint(
            "passing_score IS NULL OR passing_score BETWEEN 0 AND 100",
            name="ck_training_steps_passing_score",
        ),
    )
    op.create_index(
        "ix_training_steps_section_position", "training_steps", ["section_id", "position"]
    )
    op.create_index("ix_training_steps_document_id", "training_steps", ["document_id"])

    op.create_table(
        "training_questions",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "step_id",
            _UUID,
            sa.ForeignKey("training_steps.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("options", postgresql.JSONB(), nullable=False),
        sa.Column("correct_index", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("correct_index >= 0", name="ck_training_questions_correct_index"),
    )
    op.create_index(
        "ix_training_questions_step_position", "training_questions", ["step_id", "position"]
    )

    op.create_table(
        "training_attendance",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "step_id",
            _UUID,
            sa.ForeignKey("training_steps.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("attended_at", _TZ, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "step_id", name="uq_training_attendance_user_step"),
    )
    op.create_index("ix_training_attendance_step_id", "training_attendance", ["step_id"])

    op.create_table(
        "training_attempts",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "step_id",
            _UUID,
            sa.ForeignKey("training_steps.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("answers", postgresql.JSONB(), nullable=False),
        sa.Column("score", sa.SmallInteger(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("correct_count", sa.SmallInteger(), nullable=False),
        sa.Column("total", sa.SmallInteger(), nullable=False),
        sa.Column("created_at", _TZ, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("score BETWEEN 0 AND 100", name="ck_training_attempts_score"),
        sa.CheckConstraint(
            "correct_count >= 0 AND correct_count <= total", name="ck_training_attempts_counts"
        ),
    )
    op.create_index("ix_training_attempts_user_step", "training_attempts", ["user_id", "step_id"])
    op.create_index("ix_training_attempts_step_id", "training_attempts", ["step_id"])


def _seed() -> None:
    bind = op.get_bind()

    slug, title, description = _GENERAL
    general_id = bind.execute(
        sa.text(
            "INSERT INTO training_routes (id, slug, title, description, is_general, published) "
            "VALUES (gen_random_uuid(), :slug, :title, :description, true, true) RETURNING id"
        ),
        {"slug": slug, "title": title, "description": description},
    ).scalar_one()
    section_id = bind.execute(
        sa.text(
            "INSERT INTO training_sections (id, route_id, title, position, for_everyone) "
            "VALUES (gen_random_uuid(), :route, :title, 1, true) RETURNING id"
        ),
        {"route": general_id, "title": _SIG_SECTION},
    ).scalar_one()
    for position, (module, step_title) in enumerate(_SIG_STEPS, start=1):
        bind.execute(
            sa.text(
                "INSERT INTO training_steps (id, section_id, position, kind, title, sig_modulo) "
                "VALUES (gen_random_uuid(), :section, :position, 'sig', :title, :module)"
            ),
            {"section": section_id, "position": position, "title": step_title, "module": module},
        )

    for slug, title, owner, audience, sections in _SHELLS:
        route_id = bind.execute(
            sa.text(
                "INSERT INTO training_routes (id, slug, title, owner_area_id) "
                "SELECT gen_random_uuid(), :slug, :title, id FROM areas WHERE slug = :owner "
                "RETURNING id"
            ),
            {"slug": slug, "title": title, "owner": owner},
        ).scalar_one_or_none()
        if route_id is None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO training_route_areas (route_id, area_id) "
                "SELECT :route, id FROM areas WHERE slug = ANY(:slugs)"
            ),
            {"route": route_id, "slugs": list(audience)},
        )
        for position, (section_title, for_everyone) in enumerate(sections, start=1):
            bind.execute(
                sa.text(
                    "INSERT INTO training_sections (id, route_id, title, position, for_everyone) "
                    "VALUES (gen_random_uuid(), :route, :title, :position, :everyone)"
                ),
                {
                    "route": route_id,
                    "title": section_title,
                    "position": position,
                    "everyone": for_everyone,
                },
            )


def upgrade() -> None:
    """Create the training tables and seed the general route and the three shells."""

    _create_tables()
    _seed()


def downgrade() -> None:
    """Drop the training tables with every route, attendance and attempt."""

    for table in (
        "training_attempts",
        "training_attendance",
        "training_questions",
        "training_steps",
        "training_section_roles",
        "training_sections",
        "training_route_areas",
        "training_routes",
    ):
        op.drop_table(table)
