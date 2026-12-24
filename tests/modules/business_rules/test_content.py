"""The rule documents of ``docs/reglas`` that ship with the API (2026-12-15): all valid."""

from __future__ import annotations

from app.modules.areas.domain.catalog import MODULES
from app.modules.business_rules.domain.document import parse_document, validate_documents
from app.modules.business_rules.domain.values import MARKERS
from app.modules.business_rules.infrastructure.files import DEFAULT_ROOT

BI_DOCUMENTS = {
    "costos-y-margenes",
    "apoyos-proveedores",
    "excepciones-margen",
    "liquidacion-apoyos",
    "cotizador",
    "actualizacion-listas",
    "listas-principales",
    "validador-pedidos",
    "ajuste-criterios",
    "presupuesto-comercial",
    "seguimiento-ventas",
    "maestro-vendedores",
    "maestros",
    "ventas-margenes",
    "delegacion-clientes",
    "resumen-360",
}


def _documents():
    return [
        parse_document(path.stem, path.read_text(encoding="utf-8"))
        for path in sorted(DEFAULT_ROOT.glob("*.md"))
    ]


def test_the_rule_documents_are_valid() -> None:
    problems = validate_documents(_documents(), {module.key for module in MODULES}, MARKERS)

    assert problems == [], "\n".join(problems)


def test_every_bi_document_exists() -> None:
    assert BI_DOCUMENTS <= {document.slug for document in _documents()}


def test_every_document_has_rules() -> None:
    assert all(document.rules for document in _documents())
