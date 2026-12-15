"""A rule document of ``docs/reglas`` and the format BI reads it in (2026-12-15).

Each document is Markdown with a front matter between ``---`` lines (``titulo``, ``resumen``,
``modulos`` as an inline list, ``orden``) and one ``## <title> {#<id>}`` section per rule. A
rule lists its fields as ``- **<Etiqueta>:** …`` lines: ``Qué hace``, ``Dónde aplica`` and
``Desde`` always; ``Cálculo``, ``Excepciones``, ``Parámetro``, ``Ejemplo`` and ``Pendiente``
when they apply. The text is for BI: no routes, table names or PR numbers.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass

REQUIRED_LABELS = ("Qué hace", "Dónde aplica", "Desde")
OPTIONAL_LABELS = ("Cálculo", "Excepciones", "Parámetro", "Ejemplo", "Pendiente")
LABELS = REQUIRED_LABELS + OPTIONAL_LABELS

_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_HEADING = re.compile(r"^## (?P<title>.+?)\s*\{#(?P<id>[^}]*)\}\s*$")
_LABEL = re.compile(r"^- \*\*(?P<label>[^*]+?):\*\*")
_FENCE = re.compile(r"^\s*```")
_LINK = re.compile(r"\]\((?P<slug>[a-z0-9-]+)\.md(?:#(?P<id>[^)\s]+))?\)")
_MARKER = re.compile(r"\{\{(?P<name>[^}]+)\}\}")
# What a text for BI never carries: an API route, a backticked code name with an underscore
# (a table, a column, a function) and a pull request number.
_FORBIDDEN = (
    (re.compile(r"/v1/"), "una ruta de la API"),
    (re.compile(r"`[a-z]+_[a-z_]+`"), "un nombre de código"),
    (re.compile(r"(?<![{\w#])#\d+"), "un número de PR"),
)


class RuleFormatError(ValueError):
    """A document that cannot be read: its front matter or a heading is malformed."""

    def __init__(self, slug: str, message: str) -> None:
        super().__init__(f"{slug}: {message}")
        self.slug = slug


@dataclass(frozen=True)
class RuleRef:
    """A rule of a document: its anchor id and its title."""

    id: str
    title: str


@dataclass(frozen=True)
class RuleSection:
    """A rule with the labels of its fields and its text, for the validation."""

    id: str
    title: str
    labels: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class RuleDocument:
    """One file of ``docs/reglas``: its header, its body without the front matter and its
    rules in order."""

    slug: str
    title: str
    summary: str
    modules: tuple[str, ...]
    order: int
    body: str
    rules: tuple[RuleRef, ...]
    sections: tuple[RuleSection, ...] = ()


def _front_matter(slug: str, text: str) -> tuple[dict[str, str], str]:
    lines = text.replace("\r\n", "\n").lstrip("﻿").split("\n")
    if not lines or lines[0].strip() != "---":
        raise RuleFormatError(slug, "falta el encabezado entre líneas ---")
    try:
        end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    except StopIteration:
        raise RuleFormatError(slug, "el encabezado no se cierra con ---") from None
    values: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise RuleFormatError(slug, f"línea del encabezado sin «clave: valor»: {line!r}")
        values[key.strip()] = value.strip()
    return values, "\n".join(lines[end + 1 :]).lstrip("\n")


def _modules(slug: str, value: str) -> tuple[str, ...]:
    if not (value.startswith("[") and value.endswith("]")):
        raise RuleFormatError(slug, "«modulos» va como lista: [clave, otra]")
    return tuple(item.strip() for item in value[1:-1].split(",") if item.strip())


def _sections(slug: str, body: str) -> tuple[RuleSection, ...]:
    sections: list[RuleSection] = []
    current: tuple[str, str] | None = None
    labels: list[str] = []
    text: list[str] = []
    fenced = False

    def close() -> None:
        if current is not None:
            sections.append(RuleSection(current[0], current[1], tuple(labels), "\n".join(text)))

    for line in body.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            heading = _HEADING.match(line)
            if heading is None:
                raise RuleFormatError(slug, f"la regla no tiene id {{#…}}: {line!r}")
            close()
            current = (heading["id"].strip(), heading["title"].strip())
            labels, text = [], []
            continue
        elif not fenced and current is not None and (label := _LABEL.match(line)):
            labels.append(label["label"].strip())
        if current is not None:
            text.append(line)
    close()
    return tuple(sections)


def parse_document(slug: str, text: str) -> RuleDocument:
    """Read one rule document.

    Args:
        slug (str): The file name without ``.md``.
        text (str): The file's content.

    Returns:
        RuleDocument: Its header, body and rules.

    Raises:
        RuleFormatError: The front matter is missing or malformed, or a rule has no id.
    """

    values, body = _front_matter(slug, text)
    missing = [key for key in ("titulo", "resumen", "modulos", "orden") if not values.get(key)]
    if missing:
        raise RuleFormatError(slug, f"faltan en el encabezado: {', '.join(missing)}")
    try:
        order = int(values["orden"])
    except ValueError:
        raise RuleFormatError(slug, "«orden» es un número entero") from None
    sections = _sections(slug, body)
    return RuleDocument(
        slug=slug,
        title=values["titulo"],
        summary=values["resumen"],
        modules=_modules(slug, values["modulos"]),
        order=order,
        body=body,
        rules=tuple(RuleRef(section.id, section.title) for section in sections),
        sections=sections,
    )


def validate_documents(
    docs: Sequence[RuleDocument],
    known_modules: Collection[str],
    known_markers: Collection[str],
) -> list[str]:
    """Every problem of the format across the documents (an empty list is valid).

    Args:
        docs (Sequence[RuleDocument]): The documents, as :func:`parse_document` read them.
        known_modules (Collection[str]): The module keys of the area catalog.
        known_markers (Collection[str]): The ``{{…}}`` markers the values can fill.

    Returns:
        list[str]: One message per problem, in Spanish.
    """

    problems: list[str] = []
    ids = {doc.slug: {rule.id for rule in doc.rules} for doc in docs}
    counts = Counter(rule.id for doc in docs for rule in doc.rules)
    for doc in docs:
        where = f"{doc.slug}.md"
        for module in doc.modules:
            if module not in known_modules:
                problems.append(f"{where}: el módulo «{module}» no está en el catálogo")
        for section in doc.sections:
            rule = f"{where}#{section.id}"
            if not _ID.match(section.id):
                problems.append(f"{rule}: id inválido «{section.id}» (minúsculas y guiones)")
            if counts[section.id] > 1:
                problems.append(f"{rule}: id repetido en el contenido")
            for label in REQUIRED_LABELS:
                if label not in section.labels:
                    problems.append(f"{rule}: falta «{label}»")
            for label in section.labels:
                if label not in LABELS:
                    problems.append(f"{rule}: etiqueta desconocida «{label}»")
        for link in _LINK.finditer(doc.body):
            target, anchor = link["slug"], link["id"]
            if target not in ids or (anchor and anchor not in ids[target]):
                problems.append(f"{where}: enlace roto a {target}.md#{anchor or ''}".rstrip("#"))
        for marker in _MARKER.finditer(doc.body):
            if marker["name"].strip() not in known_markers:
                problems.append(f"{where}: valor desconocido {{{{{marker['name']}}}}}")
        for pattern, what in _FORBIDDEN:
            for found in pattern.finditer(doc.body):
                problems.append(f"{where}: tiene {what}: {found.group(0)}")
    return problems
