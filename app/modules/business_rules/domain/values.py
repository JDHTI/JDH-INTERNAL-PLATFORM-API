"""The values of Ajuste de criterios a rule document shows as they are today (2026-12-15).

A document writes ``{{parametro:<clave>}}``, ``{{proveedores_liquidacion_completa}}`` or
``{{sucursales_proveedor}}`` instead of a number BI can change, so the page never shows an old
value. When the values could not be read, the defaults show with «(valor por defecto)».
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from app.modules.cost_settings.domain.entities import PARAMETERS, THRESHOLD, BranchRule

SUPPLIERS = "proveedores_liquidacion_completa"
BRANCHES = "sucursales_proveedor"
MARKERS: frozenset[str] = frozenset(
    {f"parametro:{spec.key}" for spec in PARAMETERS} | {SUPPLIERS, BRANCHES}
)
DEFAULT_NOTE = " (valor por defecto)"
_MARKER = re.compile(r"\{\{(?P<name>[^}]+)\}\}")


@dataclass(frozen=True)
class RuleValues:
    """What the markers show: the parameters in force, the suppliers that settle their
    supports at full value (code, name), the active supplier branch rules, and whether they
    were read (``live``) or are the defaults."""

    parameters: Mapping[str, Decimal]
    settlement_suppliers: tuple[tuple[str, str | None], ...]
    branch_rules: tuple[BranchRule, ...]
    live: bool


def _number(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _parameter(key: str, value: Decimal) -> str:
    # The negotiation threshold reads in margin points (0.01 is one point); the rest are
    # percentages (0.004 is 0,4 %).
    if key == THRESHOLD:
        points = value * 100
        return f"{_number(points)} {'punto' if points == 1 else 'puntos'}"
    return f"{_number(value * 100)} %"


def _suppliers(values: RuleValues) -> str:
    names = [" ".join(part for part in item if part) for item in values.settlement_suppliers]
    return ", ".join(names) or "ninguno"


def _branches(values: RuleValues) -> str:
    lines = []
    for rule in values.branch_rules:
        centers = "; ".join(
            f"C.O. {center} → sucursal {branch}"
            for center, branch in sorted(rule.center_branches.items())
        )
        who = " ".join(part for part in (rule.supplier_nit, rule.supplier_name) if part)
        lines.append(f"{who}: {centers}; resto {rule.general_branch}")
    return " · ".join(lines) or "ninguna"


def render(body: str, values: RuleValues) -> str:
    """The document's body with each marker replaced by its value.

    Args:
        body (str): The Markdown of a document.
        values (RuleValues): The values in force, or the defaults.

    Returns:
        str: The body ready to show; a marker that is not known stays as it is.
    """

    note = "" if values.live else DEFAULT_NOTE

    def value(match: re.Match[str]) -> str:
        name = match["name"].strip()
        if name.startswith("parametro:"):
            key = name.removeprefix("parametro:")
            if key in values.parameters:
                return _parameter(key, values.parameters[key]) + note
            return match.group(0)
        if name == SUPPLIERS:
            return _suppliers(values) + note
        if name == BRANCHES:
            return _branches(values) + note
        return match.group(0)

    return _MARKER.sub(value, body)
