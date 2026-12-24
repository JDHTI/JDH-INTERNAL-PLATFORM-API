"""The binding of every format to its original sheet, whatever its area."""

from __future__ import annotations

from app.modules.sig_formats.infrastructure.environmental import ENVIRONMENTAL_BINDINGS
from app.modules.sig_formats.infrastructure.workbook import BINDINGS, Binding

ALL_BINDINGS: dict[str, Binding] = {**BINDINGS, **ENVIRONMENTAL_BINDINGS}

__all__ = ["ALL_BINDINGS"]
