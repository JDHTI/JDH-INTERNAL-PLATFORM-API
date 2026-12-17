"""The margin engine: supplier margin by channel, corrected by exceptions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from app.modules.margin_rules.domain.engine import ExceptionIndex, resolve
from app.modules.margin_rules.domain.entities import (
    MarginException,
    ProductKey,
    SupplierMargin,
    supplier_code_from_label,
)

D = Decimal
NOW = datetime(2026, 12, 17, tzinfo=UTC)
FIELDS = ("margin_list", "margin_wholesale", "margin_mass_food", "margin_market")


def supplier(code="233", food="0.18", may="0.13", mas="0.15", market="0.18"):
    return SupplierMargin(
        supplier_code=code,
        supplier_name=None,
        food=D(food) if food else None,
        mayoristas=D(may) if may else None,
        masivo_food=D(mas) if mas else None,
        market=D(market) if market else None,
    )


def exception(scope, value, margin, supplier_code=None, channel=None, active=True):
    return MarginException(
        id=uuid.uuid4(),
        supplier_code=supplier_code,
        scope=scope,
        value=value,
        channel=channel,
        margin=D(margin),
        note=None,
        is_active=active,
        created_by="bi@jdh.com.co",
        created_at=NOW,
        updated_by="bi@jdh.com.co",
        updated_at=NOW,
    )


def product(sku="1", code="233", category="ASEO", subcategory=None, group=None):
    return ProductKey(
        sku=sku, supplier_code=code, category=category, subcategory=subcategory, group=group
    )


def run(prod, sup, exceptions):
    return resolve(prod, sup, ExceptionIndex(exceptions).matches(prod))


def test_supplier_margin_only():
    result = run(product(), supplier(), [])
    assert result.values == {
        "margin_list": D("0.18"),
        "margin_wholesale": D("0.13"),
        "margin_mass_food": D("0.15"),
        "margin_market": D("0.18"),
    }
    assert result.rules == dict.fromkeys(FIELDS, "proveedor")


def test_supplier_without_a_channel_value_leaves_it_empty():
    result = run(product(), supplier(may=None), [])
    assert result.values["margin_wholesale"] is None
    assert result.rules["margin_wholesale"] is None


def test_market_without_value_takes_the_suppliers_food_not_an_exception():
    rule = exception("categoria", "ASEO", "0.20")
    result = run(product(), supplier(market=None), [rule])
    assert result.values["margin_list"] == D("0.20")
    assert result.values["margin_market"] == D("0.18")
    assert result.rules["margin_market"] == "proveedor"


def test_a_supplier_with_every_margin_blank_is_not_configured():
    blank = supplier(food=None, may=None, mas=None, market=None)
    result = run(product(), blank, [exception("categoria", "ASEO", "0.20")])
    assert result.values == dict.fromkeys(FIELDS)


def test_no_supplier_row_means_no_margin():
    result = run(product(), None, [exception("categoria", "ASEO", "0.20")])
    assert result.values == dict.fromkeys(FIELDS)
    assert result.rules == dict.fromkeys(FIELDS)


def test_market_never_takes_exceptions():
    rule = exception("categoria", "ASEO", "0.20")
    result = run(product(), supplier(), [rule])
    assert result.values["margin_list"] == D("0.20")
    assert result.rules["margin_list"] == f"excepcion:{rule.id}"
    assert result.values["margin_market"] == D("0.18")
    assert result.rules["margin_market"] == "proveedor"


def test_juniper_channel_beats_all():
    sup = supplier("930", "0.20", "0.18", "0.20", "0.20")
    rules = [
        exception("grupo", "SIROPE", "0.28", "930"),
        exception("grupo", "SIROPE", "0.22", "930", channel="mayoristas"),
    ]
    result = run(product(code="930", category="ALIMENTOS", group="SIROPE"), sup, rules)
    assert result.values["margin_list"] == D("0.28")
    assert result.values["margin_wholesale"] == D("0.22")
    assert result.values["margin_mass_food"] == D("0.28")


def test_priority_sku_over_supplier_over_general():
    rules = [
        exception("grupo", "DISPENSADORES", "0.12"),
        exception("grupo", "DISPENSADORES", "0.10", "233"),
        exception("sku", "X", "0.09", "233"),
    ]
    in_group = product(sku="Y", group="DISPENSADORES")
    assert run(in_group, supplier(), rules).values["margin_list"] == D("0.10")
    sku = product(sku="X", group="DISPENSADORES")
    result = run(sku, supplier(), rules)
    assert result.values["margin_list"] == D("0.09")
    assert result.values["margin_wholesale"] == D("0.09")
    other_supplier = product(sku="Z", code="70", group="DISPENSADORES")
    assert run(other_supplier, supplier("70"), rules).values["margin_list"] == D("0.12")


def test_supplier_exception_with_a_channel_beats_a_general_one_for_all():
    rules = [
        exception("grupo", "DISPENSADORES", "0.12"),
        exception("categoria", "ASEO", "0.19", "233", channel="food"),
    ]
    result = run(product(group="DISPENSADORES"), supplier(), rules)
    assert result.values["margin_list"] == D("0.19")
    assert result.values["margin_wholesale"] == D("0.12")


def test_group_beats_subcategory_beats_category():
    rules = [
        exception("categoria", "ASEO", "0.20", "233"),
        exception("subcategoria", "LIMPIEZA", "0.19", "233"),
        exception("grupo", "ESPONJAS", "0.21", "233"),
    ]
    full = product(subcategory="LIMPIEZA", group="ESPONJAS")
    assert run(full, supplier(), rules).values["margin_list"] == D("0.21")
    no_group = product(subcategory="LIMPIEZA", group="OTRO")
    assert run(no_group, supplier(), rules).values["margin_list"] == D("0.19")


def test_matching_ignores_case_and_accents():
    rules = [
        exception("categoria", "Aseo", "0.20", "233"),
        exception("subcategoria", "PARQUE DE MÁQUINAS", "0.14", "396"),
    ]
    assert run(product(), supplier(), rules).values["margin_list"] == D("0.20")
    machines = product(code="396", category="ALIMENTOS", subcategory="PARQUE DE MAQUINAS")
    assert run(machines, supplier("396"), rules).values["margin_list"] == D("0.14")


def test_exception_of_another_supplier_does_not_apply():
    rules = [exception("categoria", "ASEO", "0.20", "70")]
    result = run(product(), supplier(), rules)
    assert result.values["margin_list"] == D("0.18")


def test_inactive_exception_ignored():
    rules = [exception("categoria", "ASEO", "0.20", active=False)]
    assert run(product(), supplier(), rules).values["margin_list"] == D("0.18")


def test_supplier_code_from_label():
    assert supplier_code_from_label("1 - 3M COLOMBIA S.A.") == "1"
    assert supplier_code_from_label(" 443 ") == "443"
    assert supplier_code_from_label(443) == "443"
    assert supplier_code_from_label("") is None
    assert supplier_code_from_label(None) is None
