"""A complete, valid filling of any format version, with every kind of answer."""

from __future__ import annotations

from typing import Any

from app.modules.sig_formats.domain.definition import Definition, FieldSpec


def _value(definition: Definition, spec: FieldSpec, index: int) -> Any:
    if spec.type == "text":
        return f"{spec.label[:18]} {index}"
    if spec.type == "textarea":
        return f"Nota de {spec.label.lower()} {index}"
    if spec.type == "date":
        return f"2026-11-{10 + index % 15:02d}"
    if spec.type == "month":
        return "2026-11"
    if spec.type == "time":
        return f"{8 + index % 9:02d}:30"
    if spec.type == "number":
        return 1200.5 + index
    if spec.type == "site":
        return "Bogotá"
    if spec.type == "select":
        return spec.options[index % len(spec.options)]
    options = definition.scales[spec.scale]
    return options[index % len(options)].value


def sample(definition: Definition, rows: int = 2) -> tuple[dict, dict]:
    """Header and sections of a filled inspection; choices cycle through their scale."""

    header = {spec.key: _value(definition, spec, i) for i, spec in enumerate(definition.header)}
    if "semana" in header:
        header["semana"] = "2"
    if "turno" in header:
        header["turno"] = "2do turno"
    sections: dict[str, Any] = {}
    for section in definition.sections:
        if section.kind == "fields":
            sections[section.key] = {
                spec.key: _value(definition, spec, i) for i, spec in enumerate(section.fields)
            }
        elif section.kind == "table":
            table = []
            for row in range(rows):
                entry = {
                    spec.key: _value(definition, spec, row + i)
                    for i, spec in enumerate(section.columns)
                }
                if "tipo" in entry and entry["tipo"] != "Otro":
                    entry.pop("tipo_otro", None)
                table.append(entry)
            sections[section.key] = table
        else:
            answers = {}
            for i, item in enumerate(section.items):
                if item.type == "number":
                    entry = {"value": 1200.5 + i}
                else:
                    options = definition.scales[section.scale]
                    entry = {"value": options[i % len(options)].value}
                for j, spec in enumerate(section.item_fields):
                    entry[spec.key] = (
                        "Sí" if spec.key == "actualizado" else _value(definition, spec, i + j)
                    )
                answers[item.key] = entry
            sections[section.key] = answers
    return header, sections
