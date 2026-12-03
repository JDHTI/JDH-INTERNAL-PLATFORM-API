"""Reads the area's «Tiempos de entrega Proveedor» workbook.

One sheet, header in the first row: ``C.O.`` (``1`` is ``001``), ``Proveedor``, ``NIT``,
``Tiempo entrega (días)`` (empty: no days yet) and ``Tipo entrega`` (DIRECTA, INDIRECTA,
TRASLADO). Headers are matched without accents or case.
"""

from __future__ import annotations

import unicodedata
from io import BytesIO

import openpyxl

from app.core.errors import InvalidInputError
from app.modules.supplier_service_level.domain.entities import (
    DELIVERY_TYPES,
    MAX_LEAD_DAYS,
    LeadTime,
    normalize_co,
    normalize_nit,
)

_HEADERS = {
    "co": ("co", "c.o.", "centro de operacion", "centro operacion"),
    "supplier": ("proveedor", "razon social"),
    "nit": ("nit",),
    "days": ("tiempo entrega (dias)", "tiempo entrega", "dias", "tiempo de entrega"),
    "type": ("tipo entrega", "tipo de entrega"),
}


def _key(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


def _days(value: object) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        days = float(str(value).strip().replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"días inválidos «{value}»") from exc
    if days < 0 or days > MAX_LEAD_DAYS or days != int(days):
        raise ValueError(f"días fuera de rango «{value}»")
    return int(days)


def read_lead_time_workbook(content: bytes) -> tuple[list[LeadTime], list[str]]:
    """The delivery times of the workbook and the rows it could not read.

    A repeated C.O. + NIT keeps the last row.

    Raises:
        InvalidInputError: Not a workbook, or a column is missing.
    """

    try:
        workbook = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any unreadable file is the user's input
        raise InvalidInputError("El archivo no es un Excel válido (.xlsx)") from exc
    sheet = workbook.worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    header = [_key(cell) for cell in next(rows, ())]
    positions: dict[str, int] = {}
    for field, names in _HEADERS.items():
        for index, name in enumerate(header):
            if name in names:
                positions[field] = index
                break
    missing = [field for field in ("co", "nit", "days") if field not in positions]
    if missing:
        raise InvalidInputError(
            "Faltan columnas: C.O., NIT y Tiempo entrega (días) son obligatorias"
        )
    items: dict[tuple[str, str], LeadTime] = {}
    problems: list[str] = []

    def cell(row: tuple, field: str):
        index = positions.get(field)
        return None if index is None or index >= len(row) else row[index]

    for number, row in enumerate(rows, start=2):
        if not any(value not in (None, "") for value in row):
            continue
        co = normalize_co(cell(row, "co"))
        nit = normalize_nit(cell(row, "nit"))
        if not co or not nit:
            problems.append(f"Fila {number}: falta el C.O. o el NIT")
            continue
        try:
            days = _days(cell(row, "days"))
        except ValueError as exc:
            problems.append(f"Fila {number}: {exc}")
            continue
        kind = str(cell(row, "type") or "").strip().upper() or None
        if kind is not None and kind not in DELIVERY_TYPES:
            problems.append(f"Fila {number}: tipo de entrega desconocido «{kind}»")
            kind = None
        name = " ".join(str(cell(row, "supplier") or "").split()) or None
        items[(co, nit)] = LeadTime(co, nit, name, days, kind)
    workbook.close()
    return list(items.values()), problems


__all__ = ["read_lead_time_workbook"]
