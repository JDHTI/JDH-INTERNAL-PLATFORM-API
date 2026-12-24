"""The bindings of Ambiental's formats to their original Excel sheets."""

from __future__ import annotations

from app.modules.sig_formats.infrastructure.workbook import Binding

ENVIRONMENTAL_BINDINGS: dict[str, Binding] = {}

__all__ = ["ENVIRONMENTAL_BINDINGS"]
