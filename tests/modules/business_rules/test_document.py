"""The rule documents of ``docs/reglas``: parsing and the format BI reads (2026-12-15)."""

from __future__ import annotations

import pytest

from app.modules.business_rules.domain.document import (
    RuleFormatError,
    RuleRef,
    parse_document,
    validate_documents,
)

MODULES = {"validador-pedidos", "apoyos"}
MARKERS = {"parametro:umbral_variacion_listas", "proveedores_liquidacion_completa"}

HEADER = """---
titulo: Validador de pedidos
resumen: Cuándo se libera un pedido.
modulos: [validador-pedidos]
orden: 70
---
"""


def _rule(rule_id: str, title: str, *extra: str, since: bool = True) -> str:
    lines = [
        f"## {title} {{#{rule_id}}}",
        "",
        "- **Qué hace:** algo.",
        "- **Dónde aplica:** Validador de pedidos › detalle.",
        *extra,
    ]
    if since:
        lines.append("- **Desde:** 2026-12-14. Decisión de BI.")
    return "\n".join(lines) + "\n\n"


def test_a_document_is_parsed_with_its_rules() -> None:
    text = HEADER + "Introducción corta.\n\n" + _rule("a", "Primera") + _rule("b", "Segunda")

    document = parse_document("validador-pedidos", text)

    assert document.title == "Validador de pedidos"
    assert document.summary == "Cuándo se libera un pedido."
    assert document.modules == ("validador-pedidos",)
    assert document.order == 70
    assert document.rules == (RuleRef("a", "Primera"), RuleRef("b", "Segunda"))
    assert "titulo:" not in document.body and document.body.startswith("Introducción")


def test_a_heading_inside_a_formula_block_is_not_a_rule() -> None:
    formula = "- **Cálculo:**\n  ```formula\n  ## z {#z}\n  margen = 1 − costo / precio\n  ```"

    document = parse_document("validador-pedidos", HEADER + _rule("a", "Primera", formula))

    assert document.rules == (RuleRef("a", "Primera"),)


@pytest.mark.parametrize(
    "text",
    [
        _rule("a", "Sin encabezado"),
        HEADER.replace("orden: 70\n", ""),
        HEADER.replace("orden: 70", "orden: setenta"),
    ],
)
def test_missing_front_matter_or_key_is_refused(text: str) -> None:
    with pytest.raises(RuleFormatError):
        parse_document("x", text)


def test_a_clean_set_of_documents_is_valid() -> None:
    first = parse_document(
        "validador-pedidos",
        HEADER
        + _rule(
            "a",
            "Primera",
            "- **Parámetro:** {{parametro:umbral_variacion_listas}}.",
            "- **Excepciones:** ver [la otra](apoyos.md#b).",
        ),
    )
    second = parse_document(
        "apoyos", HEADER.replace("validador-pedidos", "apoyos") + _rule("b", "Otra")
    )

    assert validate_documents([first, second], MODULES, MARKERS) == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (_rule("a", "Uno") + _rule("a", "Dos"), "repetido"),
        (_rule("a", "Uno", since=False), "Desde"),
        (_rule("a", "Uno", "- **Nota:** algo."), "Nota"),
        (_rule("a", "Uno", "- **Excepciones:** [x](otro.md#nada)."), "otro.md#nada"),
        (_rule("a", "Uno", "- **Parámetro:** {{parametro:nada}}."), "parametro:nada"),
        (_rule("a", "Uno", "- **Excepciones:** lee `quotation_lines`."), "quotation_lines"),
        (_rule("a", "Uno", "- **Excepciones:** llama /v1/x."), "/v1/"),
        (_rule("a", "Uno", "- **Desde:** 2026-12-14 (#123)."), "#123"),
        (_rule("A_b", "Uno"), "A_b"),
    ],
)
def test_each_problem_is_reported(body: str, expected: str) -> None:
    document = parse_document("validador-pedidos", HEADER + body)

    problems = validate_documents([document], MODULES, MARKERS)

    assert any(expected in problem for problem in problems), problems


def test_an_unknown_module_is_reported() -> None:
    document = parse_document(
        "x", HEADER.replace("[validador-pedidos]", "[no-existe]") + _rule("a", "Uno")
    )

    assert any(
        "no-existe" in problem for problem in validate_documents([document], MODULES, MARKERS)
    )
