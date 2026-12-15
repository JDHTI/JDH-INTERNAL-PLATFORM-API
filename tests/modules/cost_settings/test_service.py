"""Ajuste de criterios: the parameters, the supplier branch rules, their history and access."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.cost_settings.domain.entities import (
    FACTOR_GENERAL,
    FACTOR_WHOLESALE,
    LIST_VARIATION,
    SUPPLIER_MINIMUM,
    THRESHOLD,
)
from tests.modules.cost_settings.conftest import COST_MANAGER, COST_READER
from tests.modules.supplier_supports.conftest import person

TEAM = "860000006"


async def test_the_defaults_are_the_quoters_until_bi_sets_one(settings) -> None:
    overview = await settings.overview(person(COST_READER))

    values = {item.spec.key: item for item in overview.parameters}
    # Increments since 2026-11-27: 0.004 is 0,4 % more; 0 is the standard cost.
    assert values[FACTOR_GENERAL].value == Decimal("0.004") and values[FACTOR_GENERAL].is_default
    assert values[FACTOR_GENERAL].spec.unit == "incremento"
    assert values[FACTOR_WHOLESALE].value == Decimal(0)
    assert values[THRESHOLD].value == Decimal("0.01")
    assert overview.can_manage is False
    threshold, factors = await settings.threshold_and_factors()
    assert threshold == Decimal("0.01") and factors["generales"] == Decimal("1.004")
    assert factors["mayoristas"] == Decimal(1)


async def test_a_parameter_changes_within_its_range_and_leaves_history(
    settings, cost_repository
) -> None:
    manager = person(COST_MANAGER)

    changed = await settings.set_parameters(
        manager, {THRESHOLD: "0,015", FACTOR_GENERAL: Decimal("0.004")}, "Ajuste de BI"
    )

    by_key = {item.spec.key: item for item in changed}
    assert by_key[THRESHOLD].value == Decimal("0.015") and not by_key[THRESHOLD].is_default
    # The factor sent with its own value is not a change.
    assert by_key[FACTOR_GENERAL].is_default
    (entry,) = cost_repository.history
    assert (entry.ref, entry.before["value"], entry.after["value"]) == (
        THRESHOLD,
        "0.01",
        "0.015000",
    )
    assert entry.actor == COST_MANAGER and entry.note == "Ajuste de BI"
    assert (await settings.threshold_and_factors())[0] == Decimal("0.015")

    with pytest.raises(InvalidInputError, match="entre 0 y 0.1"):
        await settings.set_parameters(manager, {FACTOR_GENERAL: "-0.01"})
    with pytest.raises(InvalidInputError, match="entre 0 y 0.1"):
        await settings.set_parameters(manager, {FACTOR_GENERAL: "1.004"})
    with pytest.raises(InvalidInputError, match="desconocido"):
        await settings.set_parameters(manager, {"otro": "1"})
    with pytest.raises(InvalidInputError, match="número"):
        await settings.set_parameters(manager, {THRESHOLD: "uno"})
    with pytest.raises(InvalidInputError, match="no hay nada que cambiar"):
        await settings.set_parameters(manager, {THRESHOLD: "0.015"})


async def test_an_increment_of_zero_leaves_the_standard_cost(settings) -> None:
    """2026-11-27: BI may set any family's increment to 0 (no factor)."""

    manager = person(COST_MANAGER)

    await settings.set_parameters(manager, {FACTOR_GENERAL: "0"}, "Costo estándar")

    _, factors = await settings.threshold_and_factors()
    assert factors["generales"] == Decimal(1) and factors["market"] == Decimal("1.004")
    assert factors["mayoristas"] == Decimal(1)


async def test_the_increments_of_the_general_and_wholesale_lists(settings) -> None:
    """The optimal prices of «Cambios de precio» read both (2026-12-15)."""

    assert await settings.general_increment() == Decimal("0.004")
    assert await settings.wholesale_increment() == Decimal(0)

    await settings.set_parameters(person(COST_MANAGER), {FACTOR_WHOLESALE: "0.002"}, "Mayoristas")

    assert await settings.wholesale_increment() == Decimal("0.002")


async def test_the_supplier_minimum_is_13_until_bi_changes_it(settings) -> None:
    """The «Mínimo apoyado por proveedor» of a % Margen Garantizado without its own minimum
    (2026-12-10): 13 % by default, from 0 to 50 %, read live by the supports."""

    manager = person(COST_MANAGER)
    overview = await settings.overview(manager)
    shown = {item.spec.key: item for item in overview.parameters}[SUPPLIER_MINIMUM]

    assert shown.value == Decimal("0.13") and shown.is_default and shown.spec.unit == "margen"
    assert await settings.supplier_minimum() == Decimal("0.13")

    await settings.set_parameters(manager, {SUPPLIER_MINIMUM: "0.12"}, "Nuevo mínimo")

    assert await settings.supplier_minimum() == Decimal("0.12")
    with pytest.raises(InvalidInputError, match="entre 0 y 0.5"):
        await settings.set_parameters(manager, {SUPPLIER_MINIMUM: "0.6"})


async def test_the_list_variation_threshold_is_1_until_bi_changes_it(settings) -> None:
    """The «Umbral de variación de listas» (2026-12-11): under 1 % of the current price a row
    of Listas principales is neither «sube» nor «baja»; from 0 to 10 %."""

    manager = person(COST_MANAGER)
    overview = await settings.overview(manager)
    shown = {item.spec.key: item for item in overview.parameters}[LIST_VARIATION]

    assert shown.value == Decimal("0.01") and shown.is_default and shown.spec.unit == "margen"
    assert await settings.list_variation() == Decimal("0.01")

    await settings.set_parameters(manager, {LIST_VARIATION: "0.02"}, "Umbral de 2 %")

    assert await settings.list_variation() == Decimal("0.02")
    with pytest.raises(InvalidInputError, match="entre 0 y 0.1"):
        await settings.set_parameters(manager, {LIST_VARIATION: "0.2"})


async def test_only_managers_change_and_readers_only_read(settings) -> None:
    reader = person(COST_READER)
    with pytest.raises(ForbiddenError, match="Solo quien gestiona"):
        await settings.set_parameters(reader, {THRESHOLD: "0.02"})
    with pytest.raises(ForbiddenError, match="Solo quien gestiona"):
        await settings.create_rule(reader, supplier_nit=TEAM, center_branches={"001": "002"})
    with pytest.raises(ForbiddenError, match="No tienes acceso"):
        await settings.overview(person("otro@jdh.com.co"))
    assert (await settings.overview(person("ti@jdh.com.co", admin=True))).can_manage


async def test_a_branch_rule_picks_the_branch_of_each_center(settings, cost_repository) -> None:
    manager = person(COST_MANAGER)

    rule = await settings.create_rule(
        manager,
        supplier_nit="860.000.006",
        supplier_name="  Team Foods ",
        center_branches={" 001 ": "002"},
        note="Lista de Antioquia",
    )

    assert (rule.supplier_nit, rule.general_branch, rule.center_branches) == (
        TEAM,
        "001",
        {"001": "002"},
    )
    assert rule.supplier_name == "Team Foods"
    antioquia = await settings.quote_rules("001")
    assert [(item.supplier_nit, item.branch, item.general_branch) for item in antioquia] == [
        (TEAM, "002", "001")
    ]
    # Another center takes the general branch; Nacional (no center) no rule at all.
    assert (await settings.quote_rules("003"))[0].branch is None
    assert await settings.quote_rules(None) == ()
    with pytest.raises(ConflictError, match="Ya hay una regla"):
        await settings.create_rule(manager, supplier_nit=TEAM, center_branches={"003": "002"})

    # Turned off, the supplier goes back to its highest quotation.
    off = await settings.update_rule(manager, rule.id, is_active=False, note="Compras revisa")
    assert not off.is_active and await settings.quote_rules("001") == ()
    assert cost_repository.history[-1].before["is_active"] is True
    with pytest.raises(InvalidInputError, match="queda igual"):
        await settings.update_rule(manager, rule.id, is_active=False, note="Compras revisa")
    moved = await settings.update_rule(manager, rule.id, center_branches={"001": "004"})
    assert moved.center_branches == {"001": "004"}

    await settings.delete_rule(manager, rule.id)
    assert await settings.quote_rules("001") == ()
    assert cost_repository.history[-1].after is None
    with pytest.raises(NotFoundError):
        await settings.delete_rule(manager, rule.id)


async def test_a_rule_is_checked_before_it_is_saved(settings) -> None:
    manager = person(COST_MANAGER)
    with pytest.raises(InvalidInputError, match="NIT del proveedor"):
        await settings.create_rule(manager, supplier_nit="abc", center_branches={"001": "002"})
    with pytest.raises(InvalidInputError, match="al menos un C.O."):
        await settings.create_rule(manager, supplier_nit=TEAM, center_branches={})
    with pytest.raises(InvalidInputError, match="ya toma la sucursal general"):
        await settings.create_rule(manager, supplier_nit=TEAM, center_branches={"001": "001"})
    with pytest.raises(InvalidInputError, match="Sucursal del C.O. 001"):
        await settings.create_rule(manager, supplier_nit=TEAM, center_branches={"001": "0 2"})


async def test_the_engine_reads_the_rules_once_in_a_while(settings, cost_repository) -> None:
    await settings.current()
    await settings.current()
    assert cost_repository.reads == 1
    # A change clears it: the next quotation takes it.
    await settings.set_parameters(person(COST_MANAGER), {THRESHOLD: "0.02"})
    assert (await settings.current()).value(THRESHOLD) == Decimal("0.02")


async def test_suppliers_that_settle_at_full_value(settings, cost_repository) -> None:
    manager = person(COST_MANAGER)
    assert await settings.full_support_suppliers() == frozenset()

    added = await settings.add_settlement_supplier(manager, " 399 ", "Liquida completo")

    assert added.supplier_name == "UNILEVER ANDINA S.A" and added.created_by == COST_MANAGER
    # The cache is cleared: the next validation takes it.
    assert await settings.full_support_suppliers() == frozenset({"399"})
    overview = await settings.overview(person(COST_READER))
    assert [item.supplier_code for item in overview.settlement_suppliers] == ["399"]
    assert overview.changes[0].entity == "liquidacion_proveedor"

    with pytest.raises(ConflictError):
        await settings.add_settlement_supplier(manager, "399")
    with pytest.raises(InvalidInputError, match="no está en el maestro"):
        await settings.add_settlement_supplier(manager, "1098")
    with pytest.raises(ForbiddenError):
        await settings.add_settlement_supplier(person(COST_READER), "233")

    await settings.remove_settlement_supplier(manager, "399")

    assert await settings.full_support_suppliers() == frozenset()
    assert cost_repository.history[-1].after is None
    with pytest.raises(NotFoundError):
        await settings.remove_settlement_supplier(manager, "399")
