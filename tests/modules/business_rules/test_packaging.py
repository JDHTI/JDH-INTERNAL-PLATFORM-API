"""The rule documents travel in the API image (2026-12-15): without them production would
list no document."""

from __future__ import annotations

from pathlib import Path

from app.modules.business_rules.infrastructure.files import DEFAULT_ROOT

ROOT = Path(__file__).resolve().parents[3]


def test_the_image_carries_the_rules() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()

    assert "COPY docs/reglas ./docs/reglas" in dockerfile
    # «docs» stays out of the build context but the rules come back in, after it.
    assert ignored.index("!docs/reglas") > ignored.index("docs")


def test_the_reader_looks_in_the_repo_folder() -> None:
    assert DEFAULT_ROOT == ROOT / "docs" / "reglas"
