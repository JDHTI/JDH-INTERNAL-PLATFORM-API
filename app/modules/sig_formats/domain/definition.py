"""The form of a SIG format version, and how a filled inspection is checked against it.

A definition is the JSON a migration seeds per format version (``definitions/*.json``). It
never changes once published: a new version of the SIG document is a new definition, and every
inspection keeps the version it was filled with.

- ``header``: the fields of the top of the sheet (sede, responsable, mes, ...).
- ``sections``: ``checklist`` (fixed items answered on a scale, with optional fields per item),
  ``table`` (rows the inspector adds, one per extinguisher or person) or ``fields`` (free text).
- ``scales``: the answers of a choice and their tone: ``ok`` and ``bad`` count for compliance,
  ``na`` does not.

``check`` normalizes what the app or an imported workbook sends and refuses what does not fit,
so the stored answers always read against their definition.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import InvalidInputError

FIELD_TYPES = frozenset(
    {"text", "textarea", "date", "month", "time", "number", "select", "site", "choice"}
)
SECTION_KINDS = frozenset({"checklist", "table", "fields"})
TONES = frozenset({"ok", "bad", "na"})
_MAX_LENGTH = {"text": 500, "textarea": 4000, "site": 150, "select": 150}
_MONTH = re.compile(r"^(\d{4})-(\d{2})$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)")
_MAX_ERRORS = 8


@dataclass(frozen=True)
class ScaleOption:
    value: str
    label: str
    tone: str


@dataclass(frozen=True)
class FieldSpec:
    """A value to fill: a header field, a column of a table or a field of an item."""

    key: str
    label: str
    type: str
    required: bool = False
    options: tuple[str, ...] = ()
    scale: str | None = None
    group: str | None = None
    hint: str | None = None
    # Smallest number accepted (a weight is never negative).
    minimum: float | None = None


@dataclass(frozen=True)
class ItemSpec:
    """A fixed line of a checklist. ``type`` ``number`` asks a figure instead of the scale."""

    key: str
    label: str
    number: str | None = None
    hint: str | None = None
    type: str = "choice"


@dataclass(frozen=True)
class SectionSpec:
    key: str
    title: str
    kind: str
    scale: str | None = None
    answer_label: str | None = None
    required: bool = True
    items: tuple[ItemSpec, ...] = ()
    item_fields: tuple[FieldSpec, ...] = ()
    columns: tuple[FieldSpec, ...] = ()
    fields: tuple[FieldSpec, ...] = ()
    row_label: str | None = None
    min_rows: int = 0
    max_rows: int = 100


@dataclass(frozen=True)
class Definition:
    code: str
    version: str
    issued_on: date
    title: str
    instructions: str
    notes: tuple[str, ...]
    scales: Mapping[str, tuple[ScaleOption, ...]]
    header: tuple[FieldSpec, ...]
    sections: tuple[SectionSpec, ...]
    subject: tuple[str, ...] = ()
    # Codes of the formats an indicator is computed from; empty for a format that is filled.
    sources: tuple[str, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def section(self, key: str) -> SectionSpec | None:
        return next((section for section in self.sections if section.key == key), None)

    def header_field(self, key: str) -> FieldSpec | None:
        return next((spec for spec in self.header if spec.key == key), None)

    @property
    def site_key(self) -> str | None:
        """The header field that holds the sede, when the format has one."""

        return next((spec.key for spec in self.header if spec.type == "site"), None)


@dataclass(frozen=True)
class Stats:
    """Compliance of an inspection: choices answered ``ok``/``bad``/``na``."""

    ok: int = 0
    bad: int = 0
    na: int = 0

    @property
    def answered(self) -> int:
        return self.ok + self.bad + self.na

    @property
    def score(self) -> Decimal | None:
        """Percentage of ``ok`` over what applies; ``None`` when nothing applies."""

        rated = self.ok + self.bad
        if not rated:
            return None
        return (Decimal(self.ok) * 100 / Decimal(rated)).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class CheckedAnswers:
    header: dict[str, Any]
    sections: dict[str, Any]
    stats: Stats


# --- Parsing the definition ---


def _field(raw: Mapping[str, Any], scales: Mapping[str, Any]) -> FieldSpec:
    kind = raw.get("type", "text")
    if kind not in FIELD_TYPES:
        raise ValueError(f"Unknown field type {kind!r} in {raw.get('key')!r}")
    scale = raw.get("scale")
    if kind == "choice" and scale not in scales:
        raise ValueError(f"Field {raw.get('key')!r} uses an unknown scale {scale!r}")
    if kind == "select" and not raw.get("options"):
        raise ValueError(f"Select field {raw.get('key')!r} has no options")
    return FieldSpec(
        key=str(raw["key"]),
        label=str(raw["label"]),
        type=kind,
        required=bool(raw.get("required", False)),
        options=tuple(str(option) for option in raw.get("options", ())),
        scale=scale,
        group=raw.get("group"),
        hint=raw.get("hint"),
        minimum=raw.get("min"),
    )


def _unique(keys: Sequence[str], where: str) -> None:
    if len(set(keys)) != len(keys):
        raise ValueError(f"Repeated keys in {where}")


def parse_definition(raw: Mapping[str, Any]) -> Definition:
    """Read a definition JSON; a malformed one is a programming error (``ValueError``).

    Args:
        raw (Mapping[str, Any]): The JSON of a format version.

    Returns:
        Definition: The parsed form.
    """

    scales = {
        key: tuple(
            ScaleOption(str(option["value"]), str(option["label"]), str(option["tone"]))
            for option in options
        )
        for key, options in raw.get("scales", {}).items()
    }
    for key, options in scales.items():
        if not options or any(option.tone not in TONES for option in options):
            raise ValueError(f"Scale {key!r} is empty or has an unknown tone")
    header = tuple(_field(item, scales) for item in raw.get("header", ()))
    _unique([spec.key for spec in header], "header")
    sections: list[SectionSpec] = []
    for item in raw["sections"]:
        kind = item["kind"]
        if kind not in SECTION_KINDS:
            raise ValueError(f"Unknown section kind {kind!r}")
        section = SectionSpec(
            key=str(item["key"]),
            title=str(item["title"]),
            kind=kind,
            scale=item.get("scale"),
            answer_label=item.get("answer_label"),
            required=bool(item.get("required", True)),
            items=tuple(
                ItemSpec(
                    key=str(line["key"]),
                    label=str(line["label"]),
                    number=line.get("number"),
                    hint=line.get("hint"),
                    type=line.get("type", "choice"),
                )
                for line in item.get("items", ())
            ),
            item_fields=tuple(_field(spec, scales) for spec in item.get("item_fields", ())),
            columns=tuple(_field(spec, scales) for spec in item.get("columns", ())),
            fields=tuple(_field(spec, scales) for spec in item.get("fields", ())),
            row_label=item.get("row_label"),
            min_rows=int(item.get("min_rows", 0)),
            max_rows=int(item.get("max_rows", 100)),
        )
        if kind == "checklist":
            if section.scale not in scales or not section.items:
                raise ValueError(f"Checklist {section.key!r} needs a known scale and items")
            _unique([line.key for line in section.items], section.key)
        if kind == "table" and not section.columns:
            raise ValueError(f"Table {section.key!r} has no columns")
        sections.append(section)
    _unique([section.key for section in sections], "sections")
    return Definition(
        code=str(raw["code"]),
        version=str(raw["version"]),
        issued_on=date.fromisoformat(raw["issued_on"]),
        title=str(raw["title"]),
        instructions=str(raw.get("instructions", "")),
        notes=tuple(raw.get("notes", ())),
        scales=scales,
        header=header,
        sections=tuple(sections),
        subject=tuple(raw.get("subject", ())),
        sources=tuple(raw.get("sources", ())),
        raw=dict(raw),
    )


# --- Checking a filled inspection ---


def _fold(value: str) -> str:
    return " ".join(value.split()).casefold()


class _Errors:
    def __init__(self, strict: bool = True) -> None:
        self.items: list[str] = []
        # A historical workbook may lack what the app requires: then only the types count.
        self.strict = strict

    def add(self, message: str) -> None:
        self.items.append(message)

    def raise_if_any(self) -> None:
        if not self.items:
            return
        shown = self.items[:_MAX_ERRORS]
        more = len(self.items) - len(shown)
        tail = f" (y {more} más)" if more else ""
        raise InvalidInputError("; ".join(shown) + tail)


def scale_value(options: Sequence[ScaleOption], raw: Any) -> str | None:
    """The canonical value of a scale for what was sent (its value or its label, any case).

    Returns:
        str | None: The value, or ``None`` when it is not one of the scale.
    """

    text = _fold(str(raw))
    for option in options:
        if text in (_fold(option.value), _fold(option.label)):
            return option.value
    return None


def _value(spec: FieldSpec, raw: Any, scales: Mapping[str, Any], where: str, errors: _Errors):
    """The normalized value of a field, ``None`` when empty."""

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if spec.required and errors.strict:
            errors.add(f"{where}: «{spec.label}» es obligatorio")
        return None
    kind = spec.type
    if kind in ("text", "textarea", "site"):
        text = " ".join(str(raw).split()) if kind != "textarea" else str(raw).strip()
        if len(text) > _MAX_LENGTH[kind]:
            errors.add(f"{where}: «{spec.label}» admite máximo {_MAX_LENGTH[kind]} caracteres")
            return None
        return text
    if kind == "date":
        try:
            return (raw if isinstance(raw, date) else date.fromisoformat(str(raw))).isoformat()
        except ValueError:
            errors.add(f"{where}: «{spec.label}» debe ser una fecha AAAA-MM-DD")
            return None
    if kind == "month":
        match = _MONTH.match(str(raw).strip())
        if not match or not 1 <= int(match.group(2)) <= 12:
            errors.add(f"{where}: «{spec.label}» debe ser un mes AAAA-MM")
            return None
        return match.group(0)
    if kind == "time":
        match = _TIME.match(str(raw).strip())
        if not match:
            errors.add(f"{where}: «{spec.label}» debe ser una hora HH:MM")
            return None
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    if kind == "number":
        try:
            number = Decimal(str(raw).replace(",", "."))
        except InvalidOperation:
            errors.add(f"{where}: «{spec.label}» debe ser un número")
            return None
        if not number.is_finite():
            errors.add(f"{where}: «{spec.label}» debe ser un número")
            return None
        if spec.minimum is not None and number < Decimal(str(spec.minimum)):
            errors.add(f"{where}: «{spec.label}» debe ser mínimo {spec.minimum}")
            return None
        return float(number)
    if kind == "select":
        found = next((o for o in spec.options if _fold(o) == _fold(str(raw))), None)
        if found is None:
            errors.add(f"{where}: «{spec.label}» debe ser {', '.join(spec.options)}")
        return found
    # choice
    options = scales[spec.scale]
    value = scale_value(options, raw)
    if value is None:
        allowed = ", ".join(option.value for option in options)
        errors.add(f"{where}: «{spec.label}» debe ser {allowed}")
    return value


def _tally(tones: dict[str, int], options: Sequence[ScaleOption], value: str | None) -> None:
    if value is None:
        return
    tone = next(option.tone for option in options if option.value == value)
    tones[tone] += 1


def _mapping(raw: Any, where: str, errors: _Errors) -> Mapping[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        errors.add(f"{where}: se esperaba un objeto")
        return {}
    return raw


def _unknown(raw: Mapping[str, Any], known: set[str], where: str, errors: _Errors) -> None:
    extra = sorted(set(raw) - known)
    if extra:
        errors.add(f"{where}: campos desconocidos {', '.join(extra)}")


def check(
    definition: Definition,
    header: Mapping[str, Any] | None,
    sections: Mapping[str, Any] | None,
    *,
    strict: bool = True,
) -> CheckedAnswers:
    """Validate and normalize a filled inspection against its definition.

    Args:
        definition (Definition): The format version filled.
        header (Mapping[str, Any] | None): Header values by key.
        sections (Mapping[str, Any] | None): Answers by section key: a checklist maps item
            keys to ``{"value": ..., <item field>: ...}``, a table is a list of rows by column
            key, and a fields section maps field keys to values.
        strict (bool): Refuse what is missing; ``False`` for a historical workbook, which
            keeps what it has (types still count).

    Returns:
        CheckedAnswers: The normalized answers and their compliance.

    Raises:
        InvalidInputError: When something is missing, unknown or out of its type.
    """

    errors = _Errors(strict)
    tones = {"ok": 0, "bad": 0, "na": 0}
    header = _mapping(header, "Encabezado", errors)
    _unknown(header, {spec.key for spec in definition.header}, "Encabezado", errors)
    clean_header: dict[str, Any] = {}
    for spec in definition.header:
        value = _value(spec, header.get(spec.key), definition.scales, "Encabezado", errors)
        if value is not None:
            clean_header[spec.key] = value

    sections = _mapping(sections, "Secciones", errors)
    _unknown(sections, {section.key for section in definition.sections}, "Secciones", errors)
    clean_sections: dict[str, Any] = {}
    for section in definition.sections:
        raw = sections.get(section.key)
        if section.kind == "checklist":
            clean_sections[section.key] = _checklist(section, raw, definition, tones, errors)
        elif section.kind == "table":
            clean_sections[section.key] = _table(section, raw, definition, tones, errors)
        else:
            values = _mapping(raw, section.title, errors)
            _unknown(values, {spec.key for spec in section.fields}, section.title, errors)
            clean = {}
            for spec in section.fields:
                value = _value(spec, values.get(spec.key), definition.scales, section.title, errors)
                if value is not None:
                    clean[spec.key] = value
            clean_sections[section.key] = clean
    errors.raise_if_any()
    return CheckedAnswers(header=clean_header, sections=clean_sections, stats=Stats(**tones))


def _checklist(section, raw, definition, tones, errors) -> dict[str, Any]:
    answers = _mapping(raw, section.title, errors)
    _unknown(answers, {line.key for line in section.items}, section.title, errors)
    options = definition.scales[section.scale]
    clean: dict[str, Any] = {}
    for line in section.items:
        where = f"{section.title} › {line.number + ' ' if line.number else ''}{line.label}"
        answer = answers.get(line.key)
        if answer is not None and not isinstance(answer, Mapping):
            answer = {"value": answer}
        answer = answer or {}
        _unknown(answer, {"value", *(spec.key for spec in section.item_fields)}, where, errors)
        spec = FieldSpec(
            key="value",
            label=section.answer_label or "Respuesta",
            type="number" if line.type == "number" else "choice",
            required=section.required,
            scale=section.scale,
        )
        value = _value(spec, answer.get("value"), definition.scales, where, errors)
        entry: dict[str, Any] = {}
        if value is not None:
            entry["value"] = value
            if spec.type == "choice":
                _tally(tones, options, value)
        for extra in section.item_fields:
            extra_value = _value(extra, answer.get(extra.key), definition.scales, where, errors)
            if extra_value is not None:
                entry[extra.key] = extra_value
        if entry:
            clean[line.key] = entry
    return clean


def _table(section, raw, definition, tones, errors) -> list[dict[str, Any]]:
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        errors.add(f"{section.title}: se esperaba una lista de filas")
        return []
    rows = [row for row in raw if row]
    if len(rows) < section.min_rows and errors.strict:
        errors.add(f"{section.title}: registra al menos {section.min_rows} fila(s)")
    if len(rows) > section.max_rows:
        errors.add(f"{section.title}: admite máximo {section.max_rows} filas")
        rows = rows[: section.max_rows]
    known = {spec.key for spec in section.columns}
    clean: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        where = f"{section.title} › {section.row_label or 'Fila'} {index}"
        row = _mapping(row, where, errors)
        _unknown(row, known, where, errors)
        entry: dict[str, Any] = {}
        for spec in section.columns:
            value = _value(spec, row.get(spec.key), definition.scales, where, errors)
            if value is None:
                continue
            entry[spec.key] = value
            if spec.type == "choice":
                _tally(tones, definition.scales[spec.scale], value)
        clean.append(entry)
    return clean


def subject_of(definition: Definition, header: Mapping[str, Any]) -> str | None:
    """What the inspection is about, for lists: the header values the definition names."""

    parts = [str(header[key]) for key in definition.subject if header.get(key) not in (None, "")]
    return " · ".join(parts)[:300] or None


__all__ = [
    "CheckedAnswers",
    "Definition",
    "FieldSpec",
    "ItemSpec",
    "ScaleOption",
    "SectionSpec",
    "Stats",
    "check",
    "parse_definition",
    "scale_value",
    "subject_of",
]
