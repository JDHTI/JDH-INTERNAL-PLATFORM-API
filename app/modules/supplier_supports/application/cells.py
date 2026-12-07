"""Reading the cells of a file a person or a supplier filled in by hand.

Stricter than the workbook importer: here an unreadable cell is an error to fix, not a guess
left for review.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from app.modules.supplier_supports.application import normalize as n

_ISO_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?$")
_EVERYTHING = {"TODOS", "TODAS", "TODO", "NACIONAL"}


class PercentCell(float):
    """A number from an Excel cell formatted as a percentage: it already is the fraction (the
    cell shows 0,50 % and holds 0.005). The file reader marks them; the rest of the code sees
    a plain float."""

    __slots__ = ()


# The margin columns of a support: always written in points (Daniel, 2026-12-07).
MARGIN_FIELDS = frozenset(
    {
        "supported_margin_pct",
        "target_margin_pct",
        "supplier_min_margin_pct",
        "min_margin_pct",
        "list_margin_pct",
    }
)


def _points(raw: Any, what: str) -> tuple[Decimal, bool]:
    """``(number, written with %)`` of a cell; a :class:`PercentCell` is already a fraction."""

    if isinstance(raw, PercentCell):
        value, _ = n.parse_number(float(raw), "valor")
        if value is None:  # pragma: no cover - a float always parses
            raise ValueError(f"no es un {what}: {raw!r}")
        return value * 100, True
    text = str(raw).strip()
    explicit = text.endswith("%")
    value, issues = n.parse_number(text.removesuffix("%").strip() if explicit else raw, "valor")
    if value is None or issues:
        raise ValueError(f"no es un {what}: {raw!r}")
    return value, explicit


def percent(raw: Any) -> Decimal:
    """A percentage as a fraction: ``0.18``, ``18``, ``18 %`` and ``18,5%`` are all read.

    Under 1 (in absolute value) it is already a fraction; from 1 to 100 it is in points. A
    cell Excel formats as a percentage is the fraction it holds, whatever its size.

    Raises:
        ValueError: If it is not a number or is outside -100..100.
    """

    value, explicit = _points(raw, "porcentaje")
    if explicit or abs(value) >= 1:
        value = value / 100
    if abs(value) > 1:
        raise ValueError(f"porcentaje fuera de rango: {raw!r}")
    return value


def margin(raw: Any) -> Decimal:
    """A margin as a fraction, always written in points: ``15`` = 15 %, ``0,5`` = 0,5 % and
    ``-0,5`` = -0,5 % (Daniel, 2026-12-07; ``-0,5`` used to be -50 % without a word).

    ``15 %`` reads the same, and a cell Excel formats as a percentage
    (:class:`PercentCell`) is the fraction it holds.

    Raises:
        ValueError: If it is not a number or is not between -100 % and 100 %.
    """

    value, _ = _points(raw, "margen")
    if abs(value) >= 100:
        raise ValueError(
            f"margen fuera de rango: {raw!r}. Se escribe en puntos: 15 = 15 %, 0,5 = 0,5 %"
        )
    return value / 100


_YES = {"si", "s", "x", "true", "1", "yes", "verdadero"}
_NO = {"no", "n", "false", "0", "falso"}


def flag(raw: Any) -> bool:
    """A yes/no cell: Sí, No, true, false, 1, 0 (``True``/``False`` as they are).

    Raises:
        ValueError: If it reads as neither.
    """

    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int | float) and raw in (0, 1):
        return bool(raw)
    text = n.fold(raw)
    if text in _YES:
        return True
    if text in _NO:
        return False
    raise ValueError(f"escribe Sí o No, no {raw!r}")


def choice(raw: Any, allowed: tuple[str, ...]) -> str | None:
    """The closed value a cell spells (case, accents and spaces do not matter), if any."""

    key = n.fold(raw).replace(" ", "_")
    return key if key in allowed else None


def date_cell(raw: Any) -> Any:
    """ISO dates (``2026-10-01``, common in CSV) as dates; anything else is left to the reader."""

    if isinstance(raw, str) and (found := _ISO_DATE.match(raw)):
        year, month, day = (int(part) for part in found.groups())
        try:
            return date(year, month, day)
        except ValueError:
            return raw
    return raw


def split_list(raw: Any) -> list[str]:
    """Values of a list cell or list: trimmed, upper-case, without repeats; ``TODOS`` = none."""

    parts = (
        [str(item) for item in raw]
        if isinstance(raw, (list, tuple))
        else re.split(r"[\n/,;]", str(raw))
    )
    values = list(dict.fromkeys(item.upper() for part in parts if (item := n.clean_text(part))))
    return [] if any(item in _EVERYTHING for item in values) else values
