"""The upload of the area's workbook of pending lines, to carry its reasons into the platform.

The area kept the reasons of the pending lines in a monthly workbook («PEDIDOS 10-2026.xlsx»,
sheet «Nivel de servicio»): one row per order line with ``C.O.``, ``Nro documento``,
``Referencia``, ``Cant, pendiente``, ``MOTIVO`` and ``RESPONSABLE``. Uploading it gives each
pending line of the platform the reason of its row (2026-11-30), so the history of past months
is not lost.

- A row is identified by C.O. + document + reference: SIESA repeats document numbers across
  operation centers (``PVR-5420`` is in 003 and 001). The workbook pads the number
  (``PV-00037152``); the warehouse does not (``PV-37152``).
- Only rows with a reason count; the rest are lines served in full.
- The reason is looked up by name in the catalog; the workbook's responsible is not used (the
  catalog says who answers for each reason).
- A line that already has another reason keeps it, unless the upload overwrites or the reason
  was given by the rules (2026-12-18): the workbook's then replaces it.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from app.modules.service_level.domain.entities import LineRow, Reason

MAX_ISSUES = 300
_DOCUMENT = re.compile(r"^([A-Z]+)\s*-?\s*0*(\d+)$")

# Header (normalized) → field. The first three are required.
COLUMNS = {
    "nrodocumento": "document",
    "referencia": "sku",
    "motivo": "reason",
    "co": "co",
    "fecha": "day",
    "cantpendiente": "pending",
}
REQUIRED = ("document", "sku", "reason")

# Upload states.
PROCESSING = "procesando"
DONE = "terminada"
FAILED = "fallida"


def header_key(text: object) -> str:
    """``"Cant, pendiente"`` → ``"cantpendiente"``; ``"C.O."`` → ``"co"``."""

    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return "".join(c for c in plain.lower() if c.isalnum())


def normalize_document(value: object) -> str | None:
    """``"PV-00037152"`` → ``"PV-37152"``; ``None`` when it is not a document number."""

    text = str(value or "").strip().upper()
    match = _DOCUMENT.match(text)
    if not match:
        return None
    return f"{match.group(1)}-{int(match.group(2))}"


def normalize_co(value: object) -> str | None:
    """``9`` or ``"009"`` → ``"009"``; text other than digits stays as it is."""

    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text:
        return None
    return text.zfill(3) if text.isdigit() else text


def normalize_sku(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text or None


def reason_key(name: str) -> str:
    """A reason's name, compared without accents, case or extra spaces."""

    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(plain.upper().split())


def parse_day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for pattern in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text[:10], pattern).date()
        except ValueError:
            continue
    return None


@dataclass(frozen=True)
class UploadRow:
    """A row of the workbook with a reason."""

    row: int
    co: str | None
    document: str
    sku: str
    reason: str
    day: date | None = None

    @property
    def key(self) -> tuple[str | None, str, str]:
        return (self.co, self.document, self.sku)


@dataclass(frozen=True)
class UploadIssue:
    row: int | None
    document: str | None
    sku: str | None
    co: str | None
    reason: str | None
    problem: str

    def as_dict(self) -> dict:
        return {
            "row": self.row,
            "document": self.document,
            "sku": self.sku,
            "co": self.co,
            "reason": self.reason,
            "problem": self.problem,
        }


@dataclass(frozen=True)
class ReadWorkbook:
    """What the reader found: every data row, the ones with a reason and the bad ones."""

    rows: int
    with_reason: list[UploadRow]
    issues: list[UploadIssue] = field(default_factory=list)


@dataclass
class UploadReport:
    """What an upload did (or would do, simulated)."""

    rows: int = 0
    with_reason: int = 0
    # Lines that take the reason, already had it, keep another one.
    assigned: int = 0
    unchanged: int = 0
    kept: int = 0
    # Rows the platform could not apply.
    not_found: int = 0
    not_pending: int = 0
    unknown_reason: int = 0
    conflicts: int = 0
    invalid: int = 0
    # ``YYYY-MM`` → rows with a reason and rows matched.
    months: dict[str, dict[str, int]] = field(default_factory=dict)
    # Months of rows not found that the platform has not copied yet.
    months_not_copied: list[str] = field(default_factory=list)
    issues: list[UploadIssue] = field(default_factory=list)
    issues_total: int = 0

    def issue(self, item: UploadIssue) -> None:
        self.issues_total += 1
        if len(self.issues) < MAX_ISSUES:
            self.issues.append(item)

    def as_dict(self) -> dict:
        return {
            "rows": self.rows,
            "with_reason": self.with_reason,
            "assigned": self.assigned,
            "unchanged": self.unchanged,
            "kept": self.kept,
            "not_found": self.not_found,
            "not_pending": self.not_pending,
            "unknown_reason": self.unknown_reason,
            "conflicts": self.conflicts,
            "invalid": self.invalid,
            "months": self.months,
            "months_not_copied": self.months_not_copied,
            "issues": [item.as_dict() for item in self.issues],
            "issues_total": self.issues_total,
        }


@dataclass(frozen=True)
class UploadPlan:
    """The reasons to write (reason → line keys) and the report."""

    assignments: dict[UUID, list[str]]
    report: UploadReport


def _issue(row: UploadRow, problem: str) -> UploadIssue:
    return UploadIssue(row.row, row.document, row.sku, row.co, row.reason, problem)


def _month(day: date | None) -> str:
    return day.strftime("%Y-%m") if day else "sin fecha"


def plan_upload(
    read: ReadWorkbook,
    lines: Iterable[LineRow],
    reasons: Sequence[Reason],
    *,
    overwrite: bool,
    copied_months: set[date] | None = None,
) -> UploadPlan:
    """Pair every row with a reason to the platform's lines and say what would change.

    Args:
        read (ReadWorkbook): The workbook's rows.
        lines (Iterable[LineRow]): The platform's lines of the workbook's documents.
        reasons (Sequence[Reason]): The catalog, inactive ones included.
        overwrite (bool): Replace a different reason a line already has.
        copied_months (set[date] | None): First days of the months the platform copied.

    Returns:
        UploadPlan: The assignments and the report.
    """

    report = UploadReport(rows=read.rows, with_reason=len(read.with_reason))
    for item in read.issues:
        report.invalid += 1
        report.issue(item)
    by_name = {reason_key(reason.name): reason for reason in reasons}
    indexed: dict[tuple[str, str], list[LineRow]] = defaultdict(list)
    for row in lines:
        indexed[(row.line.document or "", row.line.sku)].append(row)
    grouped: dict[tuple[str | None, str, str], list[UploadRow]] = defaultdict(list)
    for item in read.with_reason:
        grouped[item.key].append(item)
    assignments: dict[UUID, list[str]] = defaultdict(list)
    missing_months: set[str] = set()
    for (co, document, sku), rows in grouped.items():
        for item in rows:
            month = report.months.setdefault(_month(item.day), {"rows": 0, "matched": 0})
            month["rows"] += 1
        names = {reason_key(item.reason) for item in rows}
        if len(names) > 1:
            report.conflicts += len(rows)
            for item in rows:
                report.issue(_issue(item, "La misma línea trae motivos distintos en el archivo"))
            continue
        reason = by_name.get(names.pop())
        if reason is None:
            report.unknown_reason += len(rows)
            for item in rows:
                report.issue(_issue(item, "El motivo no está en el catálogo"))
            continue
        candidates = [
            row for row in indexed.get((document, sku), []) if co is None or row.line.co == co
        ]
        if not candidates:
            report.not_found += len(rows)
            for item in rows:
                problem = "La línea no está en la plataforma"
                if item.day and copied_months is not None:
                    if item.day.replace(day=1) not in copied_months:
                        missing_months.add(_month(item.day))
                        problem = "El mes aún no está copiado del DWH"
                report.issue(_issue(item, problem))
            continue
        for item in rows:
            report.months[_month(item.day)]["matched"] += 1
        pending = [row for row in candidates if row.line.is_pending]
        if not pending:
            report.not_pending += len(rows)
            for item in rows:
                report.issue(_issue(item, "En el DWH la línea no tiene pendiente"))
            continue
        for row in pending:
            if row.reason is not None and row.reason.id == reason.id:
                report.unchanged += 1
            # A reason the rules gave yields to the workbook's (2026-12-18).
            elif row.reason is not None and not overwrite and not row.reason_automatic:
                report.kept += 1
            else:
                report.assigned += 1
                assignments[reason.id].append(row.line.line_key)
    report.months = dict(sorted(report.months.items()))
    report.months_not_copied = sorted(missing_months)
    return UploadPlan(dict(assignments), report)


@dataclass(frozen=True)
class ReasonUpload:
    """One upload of the workbook: running in the background, then its report."""

    id: UUID
    filename: str
    size_bytes: int
    apply: bool
    overwrite: bool
    status: str
    report: Mapping | None
    error: str | None
    uploaded_by: str
    created_at: datetime
    finished_at: datetime | None


__all__ = [
    "COLUMNS",
    "DONE",
    "FAILED",
    "MAX_ISSUES",
    "PROCESSING",
    "REQUIRED",
    "ReadWorkbook",
    "ReasonUpload",
    "UploadIssue",
    "UploadPlan",
    "UploadReport",
    "UploadRow",
    "header_key",
    "normalize_co",
    "normalize_document",
    "normalize_sku",
    "parse_day",
    "plan_upload",
    "reason_key",
]
