"""The migrations form one line: the deploy runs ``alembic upgrade head``, which refuses to
choose between two heads (two branches that each added a migration on the same parent)."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]


# ``alembic_version.version_num`` is a varchar(32).
MAX_REVISION_LENGTH = 32


def _scripts() -> ScriptDirectory:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return ScriptDirectory.from_config(config)


def test_every_revision_id_fits_the_version_table() -> None:
    """A 33-character id migrated nothing and stopped the deploy (0135, 2026-12-21)."""

    ids = [script.revision for script in _scripts().walk_revisions()]
    long = [revision for revision in ids if len(revision) > MAX_REVISION_LENGTH]

    assert not long, f"El id de la migración pasa de {MAX_REVISION_LENGTH} caracteres: {long}"


def test_there_is_a_single_migration_head() -> None:
    heads = _scripts().get_heads()

    assert len(heads) == 1, (
        f"Varias cabezas de migración {sorted(heads)}: renumera la más nueva y encadénala "
        "después de la otra (down_revision)"
    )
