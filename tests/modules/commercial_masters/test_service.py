"""Read validation and who may curate suppliers and products."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.commercial_masters.application.service import (
    CommercialMasterService,
    LiquorTax,
)
from app.modules.commercial_masters.domain.entities import (
    BillingCenterOption,
    CommercialSupplier,
    CommercialSupplierColumnFilters,
    CustomerColumnFilters,
    CustomerFilterOptions,
    LegalSupplierColumnFilters,
    Page,
    Product,
    ProductColumnFilters,
    ProductFilterOptions,
    ProductMargins,
    ProductSupplierOption,
)
from app.modules.commercial_masters.domain.margins import MarginRow
from app.modules.commercial_masters.infrastructure.margins_file import SpreadsheetMarginReader
from app.modules.identity.domain.principal import Principal

D = Decimal


def principal(admin: bool = False) -> Principal:
    return Principal(uuid4(), "ana@jdh.com.co", "Ana", admin)


def product(sku: str = "7244", **values) -> Product:
    base = {
        "id": uuid4(),
        "sku": sku,
        "supplier_sku": None,
        "description": "Barquillo Jir Choc 24ux12.3g",
        "state": "Activo",
        "is_active": True,
        "commercial_supplier_code": "107",
        "manufacturer": None,
        "brand": "COLOMBINA",
        "category": "ALIMENTOS",
        "subcategory": None,
        "product_line": None,
        "pack_factor": D("12"),
        "inventory_unit": "UNID",
        "main_barcode": None,
    }
    return Product(**{**base, **values})


class Managers:
    async def is_manager(self, who: Principal) -> bool:
        return who.is_platform_admin

    async def can_read(self, who: Principal) -> bool:
        return who.is_platform_admin or who.is_moderator


class Repo:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.supplier = CommercialSupplier(uuid4(), "233", "FAMILIA SANCELA", True, 675, 241, None)
        self.products = {"7244": product("7244"), "1569": product("1569")}

    async def list_customers(self, *args, billing_center_code=None, salesperson=None, columns=None):
        self.calls.append(("customers", *args))
        self.customer_filters = (billing_center_code, salesperson)
        self.customer_columns = columns
        return Page([], 0, args[6], args[7])

    async def customer_options(self):
        return CustomerFilterOptions(
            channels=["HOTELES Y CLUBES"], billing_centers=[BillingCenterOption("001", "ANTIOQUIA")]
        )

    async def list_commercial_suppliers(self, query, is_active, page, size, *, columns=None):
        self.calls.append(("suppliers", query, is_active, page, size))
        self.supplier_columns = columns
        return Page([self.supplier], 1, page, size)

    async def list_legal_suppliers(self, query, nit, is_active, page, size, *, columns=None):
        self.calls.append(("legal", query, nit, is_active, page, size))
        self.legal_columns = columns
        return Page([], 0, page, size)

    async def list_products(
        self,
        query,
        brand,
        category,
        supplier,
        is_active,
        page,
        size,
        has_margin=None,
        *,
        has_consumption_tax=None,
        columns=None,
    ):
        self.product_columns = columns
        self.calls.append(
            (
                "products",
                query,
                brand,
                category,
                supplier,
                is_active,
                page,
                size,
                has_margin,
                has_consumption_tax,
            )
        )
        return Page(list(self.products.values()), len(self.products), page, size)

    async def product_options(self):
        return ProductFilterOptions(
            suppliers=[ProductSupplierOption("233", "FAMILIA SANCELA")], categories=["ASEO"]
        )

    async def get_commercial_supplier(self, code):
        return self.supplier if code == "233" else None

    async def update_commercial_supplier(self, code, fields, nits, primary):
        self.calls.append(("update", code, dict(fields), nits, primary))
        return self.supplier if code == "233" else None

    async def get_product(self, sku):
        return self.products.get(sku)

    async def update_product(self, sku, changes, actor, now):
        self.calls.append(("update_product", sku, dict(changes), actor))
        current = self.products.get(sku)
        if current is None:
            return None
        margins = {
            name.removeprefix("margin_"): value
            for name, value in changes.items()
            if name.startswith("margin_") and name != "margin_notes"
        }
        updated = replace(
            current,
            margins=replace(current.margins, **margins, updated_by=actor, source="manual"),
        )
        self.products[sku] = updated
        return updated

    async def margins_by_sku(self, skus):
        return {sku: self.products[sku] for sku in skus if sku in self.products}

    async def bulk_update_products(self, rows, actor, now):
        self.calls.append(("bulk", [dict(row) for row in rows], actor))
        return len(rows)

    async def products_with_margins(self):
        return list(self.products.values())


@pytest.fixture
def repo() -> Repo:
    return Repo()


@pytest.fixture
def service(repo) -> CommercialMasterService:
    return CommercialMasterService(
        repo, Managers(), margin_reader=SpreadsheetMarginReader(), max_upload_bytes=1024 * 1024
    )


@pytest.mark.parametrize(("page", "size"), [(0, 50), (1, 0), (1, 201)])
async def test_paging_bounds_are_enforced(service, page, size) -> None:
    with pytest.raises(InvalidInputError):
        await service.list_customers(None, None, None, None, None, None, page, size)


async def test_filters_are_cleaned_before_reaching_the_repository(service, repo) -> None:
    await service.list_customers(
        " hoteles   y clubes ", "800.116.299-1", " ", None, None, True, 1, 50
    )

    assert repo.calls[0] == (
        "customers",
        "hoteles y clubes",
        "8001162991",
        None,
        None,
        None,
        True,
        1,
        50,
    )


async def test_active_and_margin_filters_reach_the_repository(service, repo) -> None:
    await service.list_legal_suppliers("x", None, False, 1, 50)
    await service.list_products(None, None, None, None, True, 1, 50, False)

    assert repo.calls[0] == ("legal", "x", None, False, 1, 50)
    assert repo.calls[1][5] is True and repo.calls[1][8] is False
    assert repo.calls[1][9] is None


async def test_the_consumption_tax_filter_reaches_the_repository(service, repo) -> None:
    await service.list_products(None, None, " LICORES ", " 233 ", None, 1, 50)
    await service.list_products(None, None, None, None, None, 1, 50, has_consumption_tax=True)
    await service.list_products(None, None, None, None, None, 1, 50, has_consumption_tax=False)

    assert repo.calls[0][3:5] == (["LICORES"], "233") and repo.calls[0][9] is None
    assert repo.calls[1][9] is True and repo.calls[2][9] is False


async def test_several_categories_reach_the_repository(service, repo) -> None:
    await service.list_products(None, None, [" ASEO ", "LICORES", "ASEO", " "], None, None, 1, 50)
    await service.list_products(None, None, None, None, None, 1, 50)

    assert repo.calls[0][3] == ["ASEO", "LICORES"]
    assert repo.calls[1][3] == []


async def test_the_product_column_filters_are_cleaned_like_q(service, repo) -> None:
    await service.list_products(
        None,
        None,
        None,
        None,
        None,
        1,
        50,
        columns=ProductColumnFilters(
            sku=" 1177 ", description=" aceite   girasol ", supplier_sku="  ", barcode=None
        ),
    )
    assert repo.product_columns == ProductColumnFilters(
        sku="1177", description="aceite girasol", supplier_sku=None, barcode=None
    )

    await service.list_products(None, None, None, None, None, 1, 50)
    assert repo.product_columns == ProductColumnFilters()


async def test_the_customer_co_and_salesperson_filters_reach_the_repository(service, repo) -> None:
    await service.list_customers(
        None,
        None,
        None,
        None,
        None,
        None,
        1,
        50,
        billing_center_code=" 001 ",
        salesperson=" juan  ",
    )

    assert repo.customer_filters == ("001", "juan")
    assert repo.customer_columns == CustomerColumnFilters()


async def test_the_commercial_supplier_column_filters_are_cleaned_like_q(service, repo) -> None:
    await service.list_commercial_suppliers(
        None,
        None,
        1,
        50,
        columns=CommercialSupplierColumnFilters(
            code=" 23 ", name=" familia  sancela ", nit_prefix=""
        ),
    )
    assert repo.supplier_columns == CommercialSupplierColumnFilters(
        code="23", name="familia sancela"
    )

    await service.list_commercial_suppliers("233", True, 1, 50)
    assert repo.calls[-1] == ("suppliers", "233", True, 1, 50)
    assert repo.supplier_columns == CommercialSupplierColumnFilters()


async def test_the_legal_supplier_column_filters_are_cleaned_like_q(service, repo) -> None:
    await service.list_legal_suppliers(
        "x",
        "800.116.299",
        None,
        1,
        50,
        columns=LegalSupplierColumnFilters(
            nit_prefix=" 800 116 ", legal_name=" pepsico   alimentos "
        ),
    )

    assert repo.calls[-1] == ("legal", "x", "800116299", None, 1, 50)
    assert repo.legal_columns == LegalSupplierColumnFilters(
        nit_prefix="800 116", legal_name="pepsico alimentos"
    )
    await service.list_legal_suppliers(None, None, None, 1, 50)
    assert repo.legal_columns == LegalSupplierColumnFilters()


async def test_the_customer_column_filters_are_cleaned_like_q(service, repo) -> None:
    await service.list_customers(
        None,
        None,
        None,
        None,
        None,
        None,
        1,
        50,
        columns=CustomerColumnFilters(
            nit_prefix=" 800.116 ", legal_name=" salamanca  miguel ", branch_name=" "
        ),
    )

    assert repo.customer_columns == CustomerColumnFilters(
        nit_prefix="800.116", legal_name="salamanca miguel"
    )
    options = await service.customer_options()
    assert options.billing_centers[0].code == "001" and options.channels == ["HOTELES Y CLUBES"]


async def test_the_product_options_come_from_the_repository(service) -> None:
    options = await service.product_options()

    assert options.suppliers == [ProductSupplierOption("233", "FAMILIA SANCELA")]
    assert options.categories == ["ASEO"]


async def test_unknown_commercial_supplier_is_not_found(service) -> None:
    with pytest.raises(NotFoundError):
        await service.get_commercial_supplier("0")


async def test_primary_nit_must_be_among_the_confirmed_ones(service, repo) -> None:
    with pytest.raises(ForbiddenError):
        await service.update_commercial_supplier(
            principal(), "233", fields=frozenset({"confirmed_nits"}), confirmed_nits=["890900161"]
        )
    with pytest.raises(InvalidInputError, match="principal"):
        await service.update_commercial_supplier(
            principal(admin=True),
            "233",
            fields=frozenset({"confirmed_nits", "primary_nit"}),
            confirmed_nits=["890900161"],
            primary_nit="860002518",
        )

    await service.update_commercial_supplier(
        principal(admin=True),
        "233",
        fields=frozenset({"confirmed_nits", "primary_nit"}),
        confirmed_nits=["890.900.161", "860002518"],
        primary_nit="860002518",
    )
    assert repo.calls[-1] == ("update", "233", {}, ["890900161", "860002518"], "860002518")


async def test_updating_an_unknown_supplier_is_not_found(service) -> None:
    with pytest.raises(NotFoundError):
        await service.update_commercial_supplier(
            principal(admin=True), "0", fields=frozenset({"confirmed_nits"})
        )


# ---------------------------------------------------------------------- products


async def test_only_managers_edit_a_product_and_its_margins(service, repo) -> None:
    with pytest.raises(ForbiddenError):
        await service.update_product(principal(), "7244", {"margin_notes": "x"})

    await service.update_product(
        principal(admin=True),
        "7244",
        {"brand": "  COLOMBINA   SA ", "margin_notes": " Aseo 20% "},
    )

    assert repo.calls[-1] == (
        "update_product",
        "7244",
        {"brand": "COLOMBINA SA", "margin_notes": "Aseo 20%"},
        "ana@jdh.com.co",
    )


async def test_channel_margins_not_editable(service, repo) -> None:
    """Since 2026-12-17 the channel margins come from Ajuste de márgenes."""

    admin = principal(admin=True)
    repo.products["1569"] = product("1569", margins=ProductMargins(list=D("0.18")))

    for change in ({"margin_list": D("0.2")}, {"margin_wholesale": D("0.13")}):
        with pytest.raises(InvalidInputError, match="Ajuste de márgenes"):
            await service.update_product(admin, "1569", change)
    with pytest.raises(InvalidInputError, match="Ajuste de márgenes"):
        await service.set_product_margins(admin, "1569", {"margin_list": D("0.2")}, None, None)
    calls = len(repo.calls)
    # The current value, as the screen sends it back, is accepted and not written.
    await service.update_product(admin, "1569", {"margin_list": D("0.180000"), "brand": "X"})
    assert repo.calls[calls][2] == {"brand": "X"}
    await service.set_product_margins(
        admin, "1569", {"margin_list": D("0.18"), "margin_wholesale": None}, "nota", None
    )
    assert repo.calls[-1][2] == {"margin_notes": "nota"}


async def test_warehouse_fields_are_not_editable(service) -> None:
    with pytest.raises(InvalidInputError, match="is_active, state"):
        await service.update_product(
            principal(admin=True), "7244", {"state": "Activo", "is_active": True}
        )
    with pytest.raises(InvalidInputError, match="descripción"):
        await service.update_product(principal(admin=True), "7244", {"description": " "})
    with pytest.raises(NotFoundError):
        await service.update_product(principal(admin=True), "0", {"brand": "X"})
    with pytest.raises(NotFoundError):
        await service.get_product("0")


# The channel margins come from Ajuste de márgenes: the screen sends none (or the current).
FOUR: dict = {}


async def test_setting_the_margins_of_one_product_by_hand(service, repo) -> None:
    with pytest.raises(ForbiddenError):
        await service.set_product_margins(principal(), "7244", FOUR, None, None)

    await service.set_product_margins(
        principal(admin=True), " 7244 ", FOUR, "  Revisado   con compras ", None
    )

    assert repo.calls[-1] == (
        "update_product",
        "7244",
        {"margin_notes": "Revisado con compras"},
        "ana@jdh.com.co",
    )


async def test_the_employee_margin_is_optional_and_does_not_count_as_a_margin(
    service, repo
) -> None:
    admin = principal(admin=True)

    await service.set_product_margins(admin, "7244", FOUR, None, None)
    assert "margin_employee" not in repo.calls[-1][2]
    await service.set_product_margins(
        admin, "7244", FOUR, None, None, employee_margin=D("0.1500004")
    )
    assert repo.calls[-1][2]["margin_employee"] == D("0.150000")
    with pytest.raises(InvalidInputError, match="Margen Empleado JDH"):
        await service.set_product_margins(admin, "7244", FOUR, None, None, employee_margin=D("1"))

    updated = await service.update_product(admin, "1569", {"margin_employee": D("0.13")})
    assert updated.margins.employee == D("0.13") and updated.margins.defined is False
    with pytest.raises(InvalidInputError, match="Margen Empleado JDH"):
        await service.update_product(admin, "1569", {"margin_employee": D("13")})


async def test_unknown_margins_and_products_rejected(service) -> None:
    admin = principal(admin=True)

    with pytest.raises(InvalidInputError, match="desconocidos"):
        await service.set_product_margins(admin, "7244", {"margin_otro": D("0.1")}, None, None)
    with pytest.raises(NotFoundError):
        await service.set_product_margins(admin, "0", FOUR, None, None)


async def test_the_liquor_tax_stays_with_the_products_that_pay_it(service, repo) -> None:
    admin = principal(admin=True)
    repo.products["9001"] = product(
        "9001", liquor_tax=D("1200"), liquor_tax_coast=D("1350"), liquor_tax_group="0509"
    )

    with pytest.raises(InvalidInputError, match="paga impuesto licor"):
        await service.set_product_margins(admin, "9001", FOUR, None, None)

    await service.set_product_margins(
        admin, "9001", FOUR, None, LiquorTax(D("1250.12345"), D("1400"), " 0509 ")
    )
    assert repo.calls[-1][2] == {
        "margin_notes": None,
        "liquor_tax": D("1250.1235"),
        "liquor_tax_coast": D("1400.0000"),
        "liquor_tax_group": "0509",
    }

    # A product that did not pay it may start paying it; the group is required.
    await service.set_product_margins(admin, "1569", FOUR, None, LiquorTax(D("0"), D("0"), "0503"))
    assert repo.calls[-1][2]["liquor_tax_group"] == "0503"
    with pytest.raises(InvalidInputError, match="grupo impositivo"):
        await service.set_product_margins(admin, "1569", FOUR, None, LiquorTax(D("1"), D("1"), " "))
    with pytest.raises(InvalidInputError, match="negativo"):
        await service.set_product_margins(
            admin, "1569", FOUR, None, LiquorTax(D("-1"), D("1"), "0503")
        )


# ----------------------------------------------------------------- margin updater


def rows(*items: MarginRow) -> list[MarginRow]:
    return list(items)


async def test_margin_rows_ignore_channel_margins(service, repo) -> None:
    """Since 2026-12-17 a file never changes a channel margin: it is reported once."""

    repo.products["1569"] = product(
        "1569", margins=ProductMargins(list=D("0.18"), wholesale=D("0.13"), notes="vieja")
    )
    report = await service.apply_margin_rows(
        rows(
            MarginRow(2, "7244", {"margin_list": D("0.2"), "margin_wholesale": None}),
            MarginRow(3, "1569", {"margin_wholesale": D("0.14")}, "nueva", True),
            MarginRow(4, "0000", {"margin_list": D("0.2")}),
        ),
        "importacion",
        apply=True,
    )

    assert (report.rows_read, report.updated, report.unchanged) == (3, 1, 1)
    assert report.unknown_skus == ("0000",)
    assert [issue.problem for issue in report.issues] == [
        "Los márgenes por canal se calculan en Ajuste de márgenes: esas columnas se ignoraron"
    ]
    (change,) = report.changes
    assert change.sku == "1569" and change.changes == {} and change.notes == ("vieja", "nueva")
    _, written, _ = repo.calls[-1]
    assert written == [
        {
            "sku": "1569",
            "margin_notes": "nueva",
            "liquor_tax": None,
            "liquor_tax_coast": None,
            "liquor_tax_group": None,
        }
    ]


async def test_liquor_tax_by_regional_is_compared_and_written(service, repo) -> None:
    repo.products["18973"] = product("18973", liquor_tax=D("4036"))

    report = await service.apply_margin_rows(
        rows(
            MarginRow(
                2,
                "18973",
                taxes={
                    "liquor_tax": D("4036"),
                    "liquor_tax_coast": D("4144"),
                    "liquor_tax_group": "0509",
                },
            ),
            MarginRow(3, "7244", {}, "con nota", True),
        ),
        "importacion",
        apply=True,
    )

    by_sku = {change.sku: change for change in report.changes}
    assert by_sku["18973"].taxes == {
        "liquor_tax_coast": (None, D("4144")),
        "liquor_tax_group": (None, "0509"),
    }
    assert by_sku["18973"].changes == {}
    _, written, _ = repo.calls[-1]
    written = {row["sku"]: row for row in written}
    assert written["18973"]["liquor_tax_coast"] == D("4144")
    # Every row carries the same columns; a product without tax keeps none.
    assert written["7244"]["liquor_tax"] is None and set(written["7244"]) == set(written["18973"])


async def test_rows_with_unreadable_cells_are_skipped_whole(service, repo) -> None:
    report = await service.apply_margin_rows(
        rows(MarginRow(2, "7244", {"margin_list": D("0.2")}, problems=("Margen inválido: 'x'",))),
        "ana@jdh.com.co",
        apply=True,
    )

    assert report.updated == 0 and report.issues[0].problem == "Margen inválido: 'x'"
    assert report.issues[0].row_number == 2 and not repo.calls


async def test_margin_file_limits_and_permissions(service) -> None:
    admin = principal(admin=True)

    with pytest.raises(ForbiddenError):
        await service.update_margins(principal(), "m.csv", b"x", apply=False)
    with pytest.raises(InvalidInputError, match="vacío"):
        await service.update_margins(admin, "m.csv", b"", apply=False)
    with pytest.raises(InvalidInputError, match="máximo de 1 MB"):
        await service.update_margins(admin, "m.csv", b"x" * (1024 * 1024 + 1), apply=False)
    with pytest.raises(InvalidInputError, match="Formato"):
        await service.update_margins(admin, "m.pdf", b"x", apply=False)
    with pytest.raises(InvalidInputError, match="encabezado"):
        await service.update_margins(admin, "m.csv", b"a;b\n1;2\n", apply=False)


async def test_a_csv_updates_margins_end_to_end(service, repo) -> None:
    csv_text = (
        b"Referencia;Margen Lista 1;Margen Mayorista;Observaciones\n"
        b"7244;20 %;0,13;Aseo 20%\n"
        b"1569;0;;0\n"
    )
    stamp = datetime(2026, 10, 13)
    assert stamp  # the service stamps its own time

    report = await service.update_margins(principal(admin=True), "m.csv", csv_text, apply=True)

    assert report.updated == 1 and report.unchanged == 1
    row = repo.calls[-1][1][0]
    assert row["sku"] == "7244" and row["margin_notes"] == "Aseo 20%"
    assert "margin_list" not in row and len(report.issues) == 1
