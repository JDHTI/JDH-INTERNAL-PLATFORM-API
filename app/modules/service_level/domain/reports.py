"""The Excel report of Nivel de servicio, built in the background (2026-12-02).

A month is about 190,000 lines and its workbook takes about a minute and a half to write, more
than a request may wait: the report is asked for (``procesando``), written by the API process,
kept in the bucket, and downloaded once ``terminado``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

PROCESSING = "procesando"
DONE = "terminado"
FAILED = "fallido"
REPORT_STATUSES = (PROCESSING, DONE, FAILED)


@dataclass(frozen=True)
class ReportJob:
    """One asked report: its filters, where it is, and its file once written."""

    id: UUID
    since: date
    until: date
    # The other filters as asked (``co``, ``pending`` …), to show them back.
    filters: dict[str, Any]
    status: str
    file_name: str | None
    storage_key: str | None
    lines: int | None
    size_bytes: int | None
    error: str | None
    requested_by: str
    created_at: datetime
    finished_at: datetime | None


__all__ = ["DONE", "FAILED", "PROCESSING", "REPORT_STATUSES", "ReportJob"]
