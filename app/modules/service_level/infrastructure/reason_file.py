"""Reads the area's workbook of pending lines («PEDIDOS 10-2026.xlsx») for its reasons.

Columns are found by header name, wherever they are: ``Nro documento``, ``Referencia`` and
``MOTIVO`` are required; ``C.O.`` and ``Fecha`` are used when present. The sheet «Nivel de
servicio» is read when it exists, the first one otherwise. A month's workbook is about 190,000
rows and takes about a minute to read, so the upload runs in the background.
"""

from __future__ import annotations

from io import BytesIO

import openpyxl

from app.core.errors import InvalidInputError
from app.modules.service_level.domain.uploads import (
    COLUMNS,
    REQUIRED,
    ReadWorkbook,
    UploadIssue,
    UploadRow,
    header_key,
    normalize_co,
    normalize_document,
    normalize_sku,
    parse_day,
)

SHEET = "nivel de servicio"
# Rows looked at for the header.
HEADER_ROWS = 10


def read_reason_workbook(content: bytes) -> ReadWorkbook:
    """The rows with a reason of the workbook.

    Raises:
        InvalidInputError: Not a workbook, or the required columns are missing.
    """

    try:
        book = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise InvalidInputError("El archivo no es un libro de Excel (.xlsx) válido") from exc
    try:
        sheet = next(
            (ws for ws in book.worksheets if ws.title.strip().lower() == SHEET), book.worksheets[0]
        )
        rows = sheet.iter_rows(values_only=True)
        columns: dict[str, int] | None = None
        header_row = 0
        for number, row in enumerate(rows, start=1):
            found = {
                COLUMNS[key]: index
                for index, cell in enumerate(row or ())
                if (key := header_key(cell)) in COLUMNS
            }
            if all(name in found for name in REQUIRED):
                columns, header_row = found, number
                break
            if number >= HEADER_ROWS:
                break
        if columns is None:
            raise InvalidInputError(
                "No se encontraron las columnas Nro documento, Referencia y MOTIVO"
            )

        def cell(row: tuple, name: str):
            index = columns.get(name)
            return row[index] if index is not None and index < len(row) else None

        total = 0
        with_reason: list[UploadRow] = []
        issues: list[UploadIssue] = []
        for number, row in enumerate(rows, start=header_row + 1):
            if not row or all(value is None or value == "" for value in row):
                continue
            total += 1
            reason = cell(row, "reason")
            reason = str(reason).strip() if reason is not None else ""
            if not reason:
                continue
            raw_document = cell(row, "document")
            document = normalize_document(raw_document)
            sku = normalize_sku(cell(row, "sku"))
            co = normalize_co(cell(row, "co"))
            if document is None or sku is None:
                issues.append(
                    UploadIssue(
                        number,
                        str(raw_document or "") or None,
                        sku,
                        co,
                        reason,
                        "Falta el documento o la referencia, o el documento no es válido",
                    )
                )
                continue
            with_reason.append(
                UploadRow(number, co, document, sku, reason, parse_day(cell(row, "day")))
            )
        return ReadWorkbook(total, with_reason, issues)
    finally:
        book.close()


__all__ = ["read_reason_workbook"]
