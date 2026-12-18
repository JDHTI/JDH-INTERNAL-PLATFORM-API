"""To whom and to what a support is assigned, and the confirmation of a global support
(2026-12-18: a «Apoyo táctico» of SKU 10360 typed without its NIT priced all of Antioquia)."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import ConflictError
from app.modules.supplier_supports.application.service import GLOBAL_CONFIRMATION
from app.modules.supplier_supports.domain import scope
from app.modules.supplier_supports.domain.entities import SupportData

D = Decimal


def support(**values) -> SupportData:
    base = {
        "kind": "tactico_cliente",
        "calc_method": "pct_costo",
        "supplier_value": D("0.10"),
        "value_unit": "unidad",
        "commercial_supplier_id": uuid4(),
    }
    return SupportData(**{**base, **values})


@pytest.mark.parametrize(
    ("values", "kind", "label"),
    [
        (
            {"customer_nit": "800116299", "customer_branch_id": "002"},
            "sucursal",
            "Sucursal 800116299-002",
        ),
        (
            {"customer_nit": "800116299", "customer_group": "BELISARIO"},
            "cliente",
            "Cliente 800116299",
        ),
        ({"customer_group": "BELISARIO"}, "grupo", "Grupo BELISARIO"),
        (
            {"customer_nit": "800116299", "customer_group": "BELISARIO", "group_wide": True},
            "grupo",
            "Grupo BELISARIO",
        ),
        ({"regionals": ("ANTIOQUIA",)}, "regional", "Regional ANTIOQUIA"),
        (
            {"regionals": ("ANTIOQUIA",), "channels": ("RESTAURANTES",)},
            "regional",
            "Regional ANTIOQUIA · Canal RESTAURANTES",
        ),
        ({"business_units": ("FOOD SERVICE",)}, "unidad_negocio", "Unidad FOOD SERVICE"),
        ({"channels": ("HOTELES", "CLUBES")}, "canal", "Canal HOTELES, CLUBES"),
        ({}, "global", "Global: todos los clientes"),
        ({"warehouse": "MDE1"}, "global", "Global: todos los clientes · Bodega MDE1"),
    ],
)
def test_customer_scope_says_to_whom_the_support_is_assigned(values, kind, label) -> None:
    found = scope.customer_scope(support(**values))

    assert (found.kind, found.label) == (kind, label)


def test_product_scope_says_to_what_the_support_is_assigned() -> None:
    assert scope.product_scope(support(product_sku="10360")).label == "Ref. 10360"
    assert scope.product_scope(support(supplier_sku="1201031")).kind == "referencia"
    category = scope.product_scope(support(product_category="ASEO", commercial_supplier_id=None))
    assert (category.kind, category.label) == ("categoria", "Categoría ASEO")
    assert scope.product_scope(support()).label == "Todo el portafolio del proveedor"
    exception = support(kind="excepcion_margen", calc_method="margen_minimo")
    assert scope.product_scope(replace(exception, commercial_supplier_id=None)).label == (
        "Todos los productos"
    )


def test_a_support_without_customer_or_without_reference_is_global() -> None:
    # The 10360 case: a regional's support with its SKU but no NIT.
    regional = support(product_sku="10360", regionals=("ANTIOQUIA",))
    portfolio = support(customer_nit="901555778")

    assert scope.is_global(regional)
    assert scope.global_warning(regional) == (
        "Apoyo global, sin cliente: aplica a todos los clientes de Regional ANTIOQUIA"
    )
    assert scope.is_global(portfolio)
    assert scope.global_warning(portfolio) == (
        "Apoyo global, sin referencia: aplica a todo el portafolio del proveedor"
    )
    assert scope.global_warning(support()) == (
        "Apoyo global, sin cliente: aplica a todos los clientes y sin referencia: aplica a "
        "todo el portafolio del proveedor"
    )


def test_a_customer_and_reference_support_or_a_category_exception_is_not_global() -> None:
    assert not scope.is_global(support(customer_nit="901555778", product_sku="10360"))
    assert not scope.is_global(support(customer_group="BELISARIO", product_sku="10360"))
    category = support(
        kind="excepcion_margen",
        calc_method="margen_minimo_categoria",
        customer_nit="901555778",
        product_category="ASEO",
    )
    assert not scope.is_global(category)
    assert scope.global_warning(category) is None


# ------------------------------------------------------------ the master's service


def tactic(**values) -> SupportData:
    base = {
        "value_unit": "unidad",
        "kind": "tactico_cliente",
        "calc_method": "costo_neto",
        "supplier_value": D("80"),
        "reference_cost": D("100"),
        "customer_nit": "800116299",
        "product_sku": "1128",
        "valid_from": date(2026, 7, 1),
        "valid_to": date(2027, 1, 30),
    }
    return SupportData(**{**base, **values})


async def test_a_global_support_is_not_created_without_confirmation(service, manager) -> None:
    with pytest.raises(ConflictError) as raised:
        await service.create(
            manager, tactic(customer_nit=None, regionals=("ANTIOQUIA",)), supplier_code="233"
        )

    assert raised.value.extra["code"] == GLOBAL_CONFIRMATION
    [found] = raised.value.extra["global_supports"]
    assert found["position"] == 1
    assert found["customer_scope"] == "regional"
    assert found["customer_scope_label"] == "Regional ANTIOQUIA"
    assert found["product_scope_label"] == "Ref. 1128"
    assert "todos los clientes de Regional ANTIOQUIA" in found["warning"]
    assert "confirm_global" in raised.value.detail


async def test_a_confirmed_global_support_is_created(service, manager) -> None:
    view = await service.create(
        manager,
        tactic(customer_nit=None, regionals=("ANTIOQUIA",)),
        supplier_code="233",
        confirm_global=True,
    )

    assert view.support.data.customer_nit is None
    assert view.support.data.regionals == ("ANTIOQUIA",)


async def test_a_customer_and_reference_support_needs_no_confirmation(service, manager) -> None:
    view = await service.create(manager, tactic(), supplier_code="233")

    assert not scope.is_global(view.support.data)


async def test_a_batch_lists_every_global_support(service, manager) -> None:
    items = [
        (tactic(), "233"),
        (tactic(customer_nit=None, valid_from=date(2026, 8, 1)), "233"),
        (tactic(product_sku=None, valid_from=date(2026, 9, 1)), "233"),
    ]

    with pytest.raises(ConflictError) as raised:
        await service.create_many(manager, items)

    assert [item["position"] for item in raised.value.extra["global_supports"]] == [2, 3]
    assert raised.value.detail.startswith("2 apoyos son globales")


async def test_an_edit_that_clears_the_nit_asks_for_confirmation(service, manager) -> None:
    view = await service.create(manager, tactic(), supplier_code="233")

    with pytest.raises(ConflictError) as raised:
        await service.update(
            manager, view.support.id, expected_version=1, changes={"customer_nit": None}
        )
    assert raised.value.extra["code"] == GLOBAL_CONFIRMATION

    edited = await service.update(
        manager,
        view.support.id,
        expected_version=1,
        changes={"customer_nit": None},
        confirm_global=True,
    )
    assert edited.support.data.customer_nit is None


async def test_an_already_global_support_is_edited_freely(service, manager) -> None:
    view = await service.create(
        manager, tactic(customer_nit=None), supplier_code="233", confirm_global=True
    )

    edited = await service.update(
        manager, view.support.id, expected_version=1, changes={"notes": "Revisado por BI"}
    )

    assert edited.support.data.notes == "Revisado por BI"


# ------------------------------------------------------------ audit


class FakePeople:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def names_by_email(self, emails):
        if self.fail:
            raise RuntimeError("directorio caído")
        known = {"comercial@jdh.com.co": "Ana Pérez"}
        return {email.lower(): known[email.lower()] for email in emails if email.lower() in known}


async def test_a_support_shows_who_created_and_changed_it_by_name(service, manager) -> None:
    service.people = FakePeople()
    view = await service.create(manager, tactic(), supplier_code="233")

    assert view.support.created_by == "comercial@jdh.com.co"
    assert view.created_by_name == "Ana Pérez"
    assert view.updated_by_name == "Ana Pérez"
    assert view.support.created_at is not None


async def test_without_the_directory_the_master_still_loads_with_emails(service, manager) -> None:
    service.people = FakePeople(fail=True)
    view = await service.create(manager, tactic(), supplier_code="233")

    assert view.created_by_name is None and view.support.created_by == "comercial@jdh.com.co"
