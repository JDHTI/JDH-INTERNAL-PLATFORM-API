"""P.34.F.03 printed on its original sheet, with the kg the platform added up.

The sheet has one line per day of the year (rows 14 to 379) with the formulas of its totals and
indicators; they stay, and the kg that used to be typed come from the weighings.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from io import BytesIO

from app.core.errors import InvalidInputError
from app.modules.sig_formats.domain.indicator import (
    CHEMICAL,
    ELECTRONIC,
    NOT_RECYCLABLE,
    ORGANIC,
    RECYCLABLE,
    SANITARY,
    SPECIAL,
    IndicatorRow,
    one_row_per_day,
)
from app.modules.sig_formats.infrastructure.workbook import open_workbook, put

_FIRST, _LAST, _TOTAL = 14, 379, 380
_COLUMNS = 23
# Category -> the column that names its residues.
_NAMES = {
    RECYCLABLE: "E",
    NOT_RECYCLABLE: "G",
    ORGANIC: "H",
    SANITARY: "K",
    SPECIAL: "M",
    CHEMICAL: "N",
    ELECTRONIC: "P",
}
# The sheet averaged the percentage of each day; the period's is over its total kg.
_PERIOD = {
    "T": f"=(L{_TOTAL}/S{_TOTAL})*100",
    "U": f"=F{_TOTAL}/S{_TOTAL}",
    "V": f"=I{_TOTAL}/S{_TOTAL}",
    "W": f"=Q{_TOTAL}/S{_TOTAL}",
}


def write_indicator(template: bytes, rows: Sequence[IndicatorRow]) -> bytes:
    """Fill the original sheet of P.34.F.03.

    Args:
        template (bytes): The original ``.xlsx``.
        rows (Sequence[IndicatorRow]): One per date, site and area, in order.

    Returns:
        bytes: The filled ``.xlsx``.

    Raises:
        InvalidInputError: When the period has more lines than the sheet, even with one per date
            and site.
    """

    capacity = _LAST - _FIRST + 1
    # A line without kg would divide by zero in the sheet's own formulas.
    lines = [row for row in rows if row.figures.total]
    if len(lines) > capacity:
        lines = one_row_per_day(lines)
    if len(lines) > capacity:
        raise InvalidInputError(
            f"El Excel P.34.F.03 tiene {capacity} filas y el periodo necesita {len(lines)}: "
            "descárgalo por sede o por un periodo más corto"
        )
    workbook = open_workbook(template)
    sheet = workbook.worksheets[0]
    for row, line in enumerate(lines, start=_FIRST):
        put(sheet, row, "A", line.day)
        put(sheet, row, "C", line.site)
        put(sheet, row, "D", line.area)
        for category, column in _NAMES.items():
            put(sheet, row, column, ", ".join(line.residues.get(category, ())) or None)
        kg: dict[str, Decimal] = {
            "F": line.figures.of(RECYCLABLE),
            "I": line.figures.not_recyclable_total,
            "L": line.figures.of(SANITARY),
            "O": line.figures.special_chemical_total,
            "Q": line.figures.of(ELECTRONIC),
        }
        for column, value in kg.items():
            put(sheet, row, column, float(value))
    for row in range(_FIRST + len(lines), _LAST + 1):
        for column in range(1, _COLUMNS + 1):
            sheet.cell(row=row, column=column).value = None
    for column, formula in _PERIOD.items():
        sheet[f"{column}{_TOTAL}"] = formula if lines else None
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


__all__ = ["write_indicator"]
