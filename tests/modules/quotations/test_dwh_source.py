"""Warehouse reads of the quoter: bounded, parameterized and mapped."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderUnavailable
from app.modules.cost_settings.domain.entities import BranchRule, CostSettings
from app.modules.quotations.domain import pricing
from app.modules.quotations.infrastructure.dwh_source import WarehouseQuotationSource


class FakeConnection:
    """Answers every query with ``rows``, or each one in turn with ``responses``."""

    def __init__(self, rows=(), fail: bool = False, responses=None, cause=None) -> None:
        self.rows = list(rows)
        self.fail = fail
        self.cause = cause
        self.responses = list(responses) if responses is not None else None
        self.queries: list[tuple[str, tuple]] = []

    async def fetch(self, query, *args, timeout=None, settings=None):
        self.queries.append((query, args))
        self.timeout = timeout
        self.settings = settings
        if self.fail:
            raise DataProviderUnavailable("down") from self.cause
        if self.responses is not None:
            return self.responses.pop(0)
        return self.rows


async def test_last_sales_bound_by_customer_and_window() -> None:
    sale_rows = [
        {
            "sku": "12799",
            "fecha": date(2026, 10, 30),
            "nro_transaccion": "FEV-1",
            "unidad_medida_id": "C45",
            "cantidad": Decimal(45),
            "valor_bruto": Decimal(149551),
            "subtotal": Decimal(149551),
            "dscto": Decimal(0),
            "n_lineas": 3,
            "descripcion": "Vaso",
            "unidad_inventario_id": "UNID ",
            "iva_venta_pct": Decimal(19),
            "cod_proveedor": "359",
            "factor_empaque": Decimal(45),
            "estado": "I",
            "categoria": "DESECHABLES ",
            "co": "004 ",
        }
    ]
    connection = FakeConnection(
        responses=[[{"cliente_key": "K1"}, {"cliente_key": "K2"}], sale_rows]
    )
    source = WarehouseQuotationSource(connection, "consumo", sales_timeout=90)

    sales = await source.last_sales("900315138", 6)

    # The sales history has its own, longer limit (a cold cache passed 30 s).
    assert connection.timeout == 90

    keys_query, keys_args = connection.queries[0]
    assert '"consumo"."clientes"' in keys_query and keys_args == (["900315138"], None, None)
    # The sales are bound by the customer's keys, so the planner uses their index.
    query, args = connection.queries[1]
    assert '"consumo"."ventas"' in query and 'v."cliente_key" = ANY($1::text[])' in query
    assert 'naturaleza_codigo" = 2' in query and args == (["K1", "K2"], 6)
    assert connection.settings == {"jit": "off"}
    assert sales[0].net_price.quantize(Decimal("0.01")) == Decimal("3323.36")
    assert sales[0].unit == "UNID" and sales[0].sale_unit == "C45"
    assert not sales[0].is_active and sales[0].category == "DESECHABLES"
    assert 'p."categoria"' in query and sales[0].center_code == "004"
    # The last sale of each billing center, then the highest net price among them.
    assert 'PARTITION BY v."sku", v."co"' in query
    assert 'PARTITION BY l."sku" ORDER BY l.precio_neto DESC' in query
    assert "l.rn_co = 1" in query and "l.rn = 1" in query


async def test_the_highest_list_compares_only_shared_products() -> None:
    connection = FakeConnection([{"lista": "10U "}])
    source = WarehouseQuotationSource(connection, "consumo")

    assert await source.highest_price_list(["001", "10U"]) == "10U"

    query, args = connection.queries[0]
    assert '"consumo"."precios_lista_vigentes"' in query and args == (["001", "10U"],)
    assert "WHERE listas > 1" in query and '"precio_unidad_inventario" > 1' in query
    assert (
        await WarehouseQuotationSource(FakeConnection([]), "consumo").highest_price_list(
            ["001", "10U"]
        )
        is None
    )


async def test_a_branch_quotation_reads_that_branch_sales_only() -> None:
    connection = FakeConnection(responses=[[{"cliente_key": "K2"}], []])
    source = WarehouseQuotationSource(connection, "consumo", sales_timeout=90)

    await source.last_sales("900315138", 6, "002")

    keys_query, keys_args = connection.queries[0]
    assert '"id_sucursal" = $2::text' in keys_query and keys_args == (["900315138"], "002", None)
    assert connection.queries[1][1] == (["K2"], 6)


async def test_a_restricted_person_reads_only_their_branches_sales() -> None:
    """2026-12-04: the sales of a salesperson's quotation are those of the branches whose
    seller is theirs, not every branch of the NIT (SERVICIOS JDH's or another seller's)."""

    connection = FakeConnection(responses=[[{"cliente_key": "K1"}], []])
    source = WarehouseQuotationSource(connection, "consumo", sales_timeout=90)

    await source.last_sales("811021097", 12, seller_scope=("0493",))

    keys_query, keys_args = connection.queries[0]
    assert 'btrim("cod_vendedor") = ANY($3::text[])' in keys_query
    assert keys_args == (["811021097"], None, ["0493"])


async def test_a_list_last_sales_get_the_sales_limit_unless_given_one() -> None:
    source = WarehouseQuotationSource(
        FakeConnection(responses=[[{"producto_key": "P1"}], []]), "consumo", sales_timeout=90
    )

    await source.list_last_sales(["2537"], 12, ["K1"])

    # A list update from a request: the 90 s of the sales history, not the 30 s of the rest.
    assert source.connection.timeout == 90

    source.connection.responses = [[{"producto_key": "P1"}], []]
    await source.list_last_sales(["2537"], 12, ["K1"], timeout=180)

    # The main lists' sync gives its own.
    assert source.connection.timeout == 180


async def test_billing_centers_are_the_active_operation_centers() -> None:
    connection = FakeConnection(
        [
            {
                "codigo": "001",
                "descripcion": "ANTIOQUIA",
                "cod_regional": "01",
                "desc_regional": "ANTIOQUIA ",
            },
            {"codigo": "004 ", "descripcion": "COSTA", "cod_regional": None, "desc_regional": None},
            {"codigo": " ", "descripcion": "VACIO", "cod_regional": None, "desc_regional": None},
        ]
    )

    centers = await WarehouseQuotationSource(connection).billing_centers()

    query = connection.queries[0][0]
    assert '"consumo"."centros_operacion"' in query and "\"estado\" = 'A'" in query
    assert [(item.code, item.name) for item in centers] == [
        ("001", "ANTIOQUIA"),
        ("004", "COSTA"),
    ]
    # The center's own regional, apart from the liquor tax one.
    assert (centers[0].regional_code, centers[0].regional_name) == ("01", "ANTIOQUIA")
    assert centers[1].regional_name is None


async def test_items_carry_the_category() -> None:
    connection = FakeConnection(
        [
            {
                "sku": "26278",
                "descripcion": "Ginebra",
                "unidad_inventario_id": "UNID",
                "iva_venta_pct": Decimal(5),
                "cod_proveedor": "359",
                "factor_empaque": Decimal(12),
                "estado": "A",
                "categoria": "LICORES",
            },
            {
                "sku": "1485",
                "descripcion": "Sin categoría",
                "unidad_inventario_id": "UNID",
                "iva_venta_pct": Decimal(19),
                "cod_proveedor": None,
                "factor_empaque": None,
                "estado": "A",
                "categoria": None,
            },
        ]
    )

    items = await WarehouseQuotationSource(connection).items(["26278", "1485"])

    assert '"categoria"' in connection.queries[0][0]
    assert items["26278"].category == "LICORES" and items["1485"].category is None


class FakeCostRules:
    """The two rules of the migration ``0092_cost_settings``."""

    async def quote_rules(self, center):
        return CostSettings(
            {},
            (
                BranchRule(uuid4(), "800245795", "001", {"003": "003"}, True),
                BranchRule(uuid4(), "860000006", "001", {"001": "002"}, True),
                BranchRule(uuid4(), "900000001", "001", {"003": "009"}, False),
            ),
        ).quote_rules(center)


async def test_costs_compare_quotation_and_inventory_of_the_list_warehouse() -> None:
    snapshot = datetime(2026, 11, 3, 8, 18)
    connection = FakeConnection(
        [
            {
                "sku": "12779",
                "linea": "DESPENSA",
                "estado": "A",
                "costo_cot": None,
                "costo_descartado": Decimal("80552"),
                "costo_inv": Decimal("2049"),
                "existencia": Decimal(0),
                "foto": snapshot,
            },
            {
                "sku": "1081",
                "linea": "REFRIGERADOS",
                "estado": "I",
                "costo_cot": Decimal("13104"),
                "costo_descartado": None,
                "costo_inv": None,
                "existencia": None,
                "foto": None,
            },
        ]
    )
    source = WarehouseQuotationSource(connection, cost_rules=FakeCostRules())

    costs = await source.costs(["12779", "1081"], pricing.stock_plan("10U", "003"))

    query, args = connection.queries[0]
    assert '"consumo"."inventario_fecha"' in query
    assert '"consumo"."cotizaciones_proveedores"' in query
    assert "es_vigente" in query and "percentile_cont" in query
    # Other lines read warehouse 1, frozen and refrigerated ones warehouse 2. List 10U is
    # Centro: the supplier branch rules of C.O. 003 go along (2026-11-25), Lactalis' 003
    # first, its 001 next; Team Foods has no branch for Centro, so its general one.
    assert args == (
        ["12779", "1081"],
        ["800245795", "860000006"],
        ["BTA9"],
        ["BTA8"],
        ["003", None],
        Decimal(3),
        ["001", "001"],
    )
    assert "min(a.prio) OVER" in query and 'trim(c."proveedor_sucursal_id") = r.branch' in query
    assert costs["12779"].discarded_quote == Decimal("80552")
    assert costs["12779"].quote_cost is None and costs["12779"].inventory_cost == Decimal("2049")
    assert costs["12779"].snapshot_date == date(2026, 11, 3)
    # Only warehouses with stock give the cost; with none, the last average cost stays.
    assert 'f."existencia" > 0' in query
    assert costs["12779"].inventory_stocked is False
    assert costs["1081"].inventory_stocked is None
    assert costs["1081"].quote_cost == Decimal("13104") and not costs["1081"].is_active
    await source.costs(["1"], pricing.stock_plan("1", None))
    # List 1 takes the highest cost among its warehouses, for every line, and no branch
    # rule applies (no center): the highest quotation of each supplier.
    assert connection.queries[1][1][2] == connection.queries[1][1][3]
    assert connection.queries[1][1][1] == [] and connection.queries[1][1][4] == []
    assert "BAQ10" in connection.queries[1][1][2]
    # Warehouses chosen in a center: the cold room for cold lines, the rest for the others.
    await source.costs(["1"], pricing.warehouse_plan("001", ["MDE1", "MDE3", "MDE4"]))
    assert connection.queries[2][1][2:4] == (["MDE1", "MDE4"], ["MDE3"])
    assert await source.costs([], pricing.stock_plan("1", None)) == {}


async def test_a_warehouse_at_zero_never_stands_in_for_one_with_stock() -> None:
    # 11772 (2026-12-15): BTA9 has 1 unit at a placeholder cost ($0.75); OCC1 and OCC14
    # are at zero with $251,946. The quotation sets the cost, not the warehouses at zero.
    connection = FakeConnection(
        [
            {
                "sku": "11772",
                "linea": "VAJILLA Y CRISTALERIA",
                "estado": "A",
                "costo_cot": Decimal("11372"),
                "costo_descartado": None,
                "costo_inv_existencia": None,
                "costo_inv": Decimal("251946"),
                "con_existencia": True,
                "existencia": Decimal(1),
                "foto": None,
            }
        ]
    )

    costs = await WarehouseQuotationSource(connection).costs(
        ["11772"], pricing.stock_plan("1", None)
    )

    assert 'bool_or(f."existencia" > 0)' in connection.queries[0][0]
    info = costs["11772"]
    assert info.inventory_cost is None and info.inventory_stocked is True
    assert pricing.effective_cost(info.quote_cost, info.inventory_cost, Decimal(1)) == (
        Decimal("11372.0000"),
        "cotizacion",
    )


async def test_center_warehouses_read_main_and_spot_request_ones_by_code() -> None:
    connection = FakeConnection(
        [
            {"codigo": "MDE1", "descripcion": "PRINCIPAL MEDELLIN", "co": "001", "clase": "BP"},
            {"codigo": "MDE4", "descripcion": "SOLICITUDES PUNTUALES", "co": "001", "clase": "BSP"},
            {"codigo": "MDE27", "descripcion": "PROMOCIONES", "co": "001", "clase": "PROMO"},
        ]
    )

    found = await WarehouseQuotationSource(connection).center_warehouses()

    query, args = connection.queries[0]
    assert '"consumo"."bodegas"' in query and "clasificacion_bodega" in query
    # By the code, never by the description: other SIESA groups share the name.
    assert args == (["BP", "BSP"], "PROMO") and "desc_clasificacion" not in query
    # The promotional ones come by their flag.
    assert "\"promocional\" = 'Si'" in query
    assert [(item.code, item.center_code, item.classification) for item in found] == [
        ("MDE1", "001", "BP"),
        ("MDE4", "001", "BSP"),
        ("MDE27", "001", "PROMO"),
    ]


async def test_price_list_exists() -> None:
    assert await WarehouseQuotationSource(FakeConnection([{"?column?": 1}])).price_list_exists(
        "C01"
    )
    assert not await WarehouseQuotationSource(FakeConnection()).price_list_exists("C02")


async def test_sellers_match_the_email_lower_case() -> None:
    connection = FakeConnection([{"codigo": "0051 ", "nombre": "PEREZ", "correo": "A@JDH.COM.CO"}])

    sellers = await WarehouseQuotationSource(connection).sellers(" A@jdh.com.co ")

    assert connection.queries[0][1] == ("a@jdh.com.co",)
    assert sellers[0].code == "0051" and sellers[0].email == "a@jdh.com.co"


async def test_seller_contact_by_code() -> None:
    connection = FakeConnection(
        [{"codigo": "0051 ", "nombre": "PEREZ ANA", "correo": "A@JDH.COM.CO", "celular": " 300 "}]
    )

    contact = await WarehouseQuotationSource(connection).seller_contact(" 0051")

    query, args = connection.queries[0]
    assert '"consumo"."vendedores"' in query and '"celular"' in query and args == ("0051",)
    assert (contact.code, contact.email, contact.phone) == ("0051", "a@jdh.com.co", "300")
    assert await WarehouseQuotationSource(FakeConnection()).seller_contact("1") is None


async def test_a_customer_without_branches_reads_no_sales() -> None:
    connection = FakeConnection(responses=[[]])

    assert await WarehouseQuotationSource(connection).last_sales("1", 6) == []
    assert len(connection.queries) == 1


async def test_outage_is_a_503_and_schema_is_checked() -> None:
    with pytest.raises(DependencyUnavailableError, match="No se pudo consultar"):
        await WarehouseQuotationSource(FakeConnection(fail=True)).branches("1")
    # A read that runs out of time says so.
    slow = FakeConnection(fail=True, cause=TimeoutError())
    with pytest.raises(DependencyUnavailableError, match="tardó más de 30 s"):
        await WarehouseQuotationSource(slow).branches("1")
    with pytest.raises(ValueError):
        WarehouseQuotationSource(FakeConnection(), 'consumo"; drop')
