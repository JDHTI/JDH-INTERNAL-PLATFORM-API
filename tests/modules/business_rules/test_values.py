"""The values of Ajuste de criterios shown in the rule documents (2026-12-15)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from app.modules.business_rules.domain.values import MARKERS, RuleValues, render
from app.modules.business_rules.infrastructure.values import CostSettingsValues
from app.modules.cost_settings.domain.entities import (
    PARAMETERS,
    BranchRule,
    CostSettings,
    SettlementSupplier,
)

PARAMETER_VALUES = {
    "incremento_costo_generales": Decimal("0.004"),
    "incremento_costo_market": Decimal("0.004"),
    "incremento_costo_mayoristas": Decimal("0"),
    "umbral_negociacion": Decimal("0.01"),
    "minimo_apoyado_proveedor": Decimal("0.13"),
    "umbral_variacion_listas": Decimal("0.01"),
}
SUPPLIERS = (("233", "FAMILIA"), ("399", "UNILEVER ANDINA"))
RULE = BranchRule(uuid4(), "900123456", "001", {"001": "002"}, True, "TEAM FOODS")


def _values(live: bool = True) -> RuleValues:
    return RuleValues(PARAMETER_VALUES, SUPPLIERS, (RULE,), live)


def test_parameters_are_formatted_for_reading() -> None:
    text = render(
        "{{parametro:incremento_costo_generales}} · {{parametro:umbral_variacion_listas}} · "
        "{{parametro:minimo_apoyado_proveedor}} · {{parametro:umbral_negociacion}} · "
        "{{parametro:incremento_costo_mayoristas}}",
        _values(),
    )

    assert text == "0,4 % · 1 % · 13 % · 1 punto · 0 %"


def test_suppliers_and_branch_rules_are_listed() -> None:
    assert render("{{proveedores_liquidacion_completa}}", _values()) == (
        "233 FAMILIA, 399 UNILEVER ANDINA"
    )
    assert render("{{sucursales_proveedor}}", _values()) == (
        "900123456 TEAM FOODS: C.O. 001 → sucursal 002; resto 001"
    )
    empty = RuleValues(PARAMETER_VALUES, (), (), True)
    assert render("{{proveedores_liquidacion_completa}}", empty) == "ninguno"


def test_not_live_values_say_they_are_defaults() -> None:
    assert render("{{parametro:umbral_variacion_listas}}", _values(live=False)) == (
        "1 % (valor por defecto)"
    )


def test_a_text_without_markers_is_left_as_it_is() -> None:
    assert render("Sin valores: 50 % y {llaves}.", _values()) == "Sin valores: 50 % y {llaves}."


def test_every_cost_parameter_has_a_marker() -> None:
    assert {f"parametro:{spec.key}" for spec in PARAMETERS} <= MARKERS
    assert {"proveedores_liquidacion_completa", "sucursales_proveedor"} <= MARKERS


class Service:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def current(self) -> CostSettings:
        if self.fail:
            raise RuntimeError("base caída")
        return CostSettings(
            {**PARAMETER_VALUES, "umbral_variacion_listas": Decimal("0.02")}, (RULE,)
        )


class Repository:
    async def settlement_suppliers(self) -> list[SettlementSupplier]:
        return [SettlementSupplier("233", "FAMILIA")]


async def test_the_values_come_from_the_settings() -> None:
    values = await CostSettingsValues(Service(), Repository(), PARAMETER_VALUES).values()

    assert values.live
    assert values.parameters["umbral_variacion_listas"] == Decimal("0.02")
    assert values.settlement_suppliers == (("233", "FAMILIA"),)
    assert values.branch_rules == (RULE,)


async def test_a_failing_source_gives_the_defaults() -> None:
    values = await CostSettingsValues(Service(fail=True), Repository(), PARAMETER_VALUES).values()

    assert values.live is False
    assert values.parameters == PARAMETER_VALUES
    assert values.settlement_suppliers == () and values.branch_rules == ()
