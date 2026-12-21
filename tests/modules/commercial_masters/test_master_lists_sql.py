"""The column filters of the customer and supplier masters compile for PostgreSQL and say what
they should, and the filters that already existed keep their SQL (no database: the statements
are captured, as in ``test_products_sql``)."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import func, or_, select

from app.modules.commercial_masters.domain.entities import (
    CommercialSupplierColumnFilters,
    CustomerColumnFilters,
    LegalSupplierColumnFilters,
    nit_search_prefix,
)
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    CommercialSupplierNitModel,
    CustomerModel,
)
from app.modules.commercial_masters.infrastructure.repository import (
    SqlAlchemyCommercialMasterRepository,
)
from tests.modules.commercial_masters.test_products_sql import _Database, _sql

_FOLD = "translate(lower({}), 'áéíóúüñ', 'aeiouun')"


def _text(statement) -> str:
    return _sql(statement).replace("%%", "%")


def test_a_nit_typed_to_search_drops_dots_and_a_dashed_check_digit() -> None:
    assert nit_search_prefix("800.116.299-1") == "800116299"
    assert nit_search_prefix("800 116") == "800116"
    assert nit_search_prefix(" 8001162991 ") == "8001162991"
    assert nit_search_prefix("abc") is None and nit_search_prefix(None) is None


async def test_the_customer_search_by_q_and_salesperson_keeps_its_sql() -> None:
    """The words criterion moved to the shared helper without changing what it asks."""

    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_customers("Salamanca ÁNGEL", None, None, None, None, None, 1, 50)
    await repo.list_customers(
        "800.116.299-1", None, None, None, None, None, 1, 50, salesperson="Pérez juan"
    )

    def plain(column):
        return func.translate(func.lower(column), "áéíóúüñ", "aeiouun")

    names = [
        or_(
            plain(CustomerModel.legal_name).contains(token, autoescape=True),
            plain(CustomerModel.branch_name).contains(token, autoescape=True),
            plain(CustomerModel.business_group).contains(token, autoescape=True),
        )
        for token in ("salamanca", "angel")
    ]
    seller = [
        plain(CustomerModel.salesperson_name).contains(token, autoescape=True)
        for token in ("perez", "juan")
    ]
    order = (
        CustomerModel.is_active.desc(),
        CustomerModel.legal_name,
        CustomerModel.nit,
        CustomerModel.branch_id,
    )
    before_names = select(CustomerModel).where(*names).order_by(*order)
    before_nit = (
        select(CustomerModel)
        .where(CustomerModel.nit.startswith("800116299", autoescape=True), *seller)
        .order_by(*order)
    )
    _, names_page, _, nit_page = database.statements
    assert _text(names_page) == _text(before_names.offset(0).limit(50))
    assert _text(nit_page) == _text(before_nit.offset(0).limit(50))


async def test_the_customer_column_filters_reach_the_sql() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_customers(
        None,
        None,
        None,
        None,
        None,
        None,
        1,
        50,
        columns=CustomerColumnFilters(
            nit_prefix="800.116.299-1",
            legal_name="Ángel salamanca",
            branch_name="texas",
            establishment_name="bbq_",
        ),
    )

    count, page = map(_text, database.statements)
    for query in (count, page):
        assert "customers.nit ILIKE '800116299' || '%' ESCAPE '/'" in query
        legal = _FOLD.format("customers.legal_name")
        assert f"{legal} LIKE '%' || 'angel' || '%' ESCAPE '/'" in query
        assert f"{legal} LIKE '%' || 'salamanca' || '%' ESCAPE '/'" in query
        assert f"{_FOLD.format('customers.branch_name')} LIKE '%' || 'texas'" in query
        assert f"{_FOLD.format('customers.establishment_name')} LIKE '%' || 'bbq/_'" in query
    assert (
        "ORDER BY CASE WHEN (lower(customers.nit) = '800116299') THEN 0 ELSE 1 END, "
        "customers.is_active DESC, customers.legal_name, customers.nit, customers.branch_id"
    ) in page


async def test_a_nit_prefix_without_digits_matches_no_customer() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_customers(
        None, None, None, None, None, None, 1, 50, columns=CustomerColumnFilters(nit_prefix="abc")
    )

    count, page = map(_text, database.statements)
    assert "WHERE false" in count and "WHERE false" in page
    assert "CASE WHEN" not in page


async def test_the_commercial_supplier_column_filters_reach_the_sql() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_commercial_suppliers(
        None,
        None,
        1,
        50,
        columns=CommercialSupplierColumnFilters(
            code="23", name="Familia Sancela", nit_prefix="800.116-2"
        ),
    )

    count, page = map(_text, database.statements)
    on_supplier = "commercial_supplier_nits.commercial_supplier_id = commercial_suppliers.id AND "
    for query in (count, page):
        assert "commercial_suppliers.code ILIKE '23' || '%' ESCAPE '/'" in query
        name = _FOLD.format("commercial_suppliers.name")
        assert f"{name} LIKE '%' || 'familia' || '%' ESCAPE '/'" in query
        assert f"{name} LIKE '%' || 'sancela' || '%' ESCAPE '/'" in query
        assert (
            f"EXISTS (SELECT * \nFROM commercial_supplier_nits \nWHERE {on_supplier}"
            "(commercial_supplier_nits.nit ILIKE '800116' || '%' ESCAPE '/'))"
        ) in query
    assert (
        "ORDER BY CASE WHEN (lower(commercial_suppliers.code) = '23') THEN 0 ELSE 1 END, "
        "CASE WHEN (EXISTS (SELECT * \nFROM commercial_supplier_nits \nWHERE "
        f"{on_supplier}commercial_supplier_nits.nit = '800116')) THEN 0 ELSE 1 END, "
        "commercial_suppliers.is_active DESC, commercial_suppliers.name, "
        "commercial_suppliers.code"
    ) in page


def _supplier(code: str) -> CommercialSupplierModel:
    return CommercialSupplierModel(
        id=uuid4(),
        code=code,
        name=f"PROVEEDOR {code}",
        is_active=True,
        product_count=1,
        active_product_count=1,
    )


def _nit(supplier: CommercialSupplierModel, nit: str, links: int, primary: bool):
    return CommercialSupplierNitModel(
        id=uuid4(),
        commercial_supplier_id=supplier.id,
        nit=nit,
        product_links=links,
        is_primary=primary,
        confirmed=primary,
    )


async def test_the_listed_commercial_suppliers_carry_their_nits_in_one_query() -> None:
    first, second, alone = _supplier("233"), _supplier("107"), _supplier("999")
    database = _Database(
        [object(), object(), object()],
        [(first,), (second,), (alone,)],
        [
            (_nit(first, "800116299", 3, False),),
            (_nit(second, "890903939", 9, False),),
            (_nit(first, "900123456", 1, True),),
        ],
    )
    repo = SqlAlchemyCommercialMasterRepository(database)

    page = await repo.list_commercial_suppliers(None, None, 1, 50)

    assert len(database.statements) == 3
    nits_query = _text(database.statements[2])
    assert nits_query.startswith("SELECT commercial_supplier_nits.id")
    assert "commercial_supplier_nits.commercial_supplier_id IN (" in nits_query
    assert all(str(row.id) in nits_query for row in (first, second, alone))
    by_code = {item.code: item for item in page.items}
    # The primary NIT first, then by linked products, as the detail gives them.
    assert [n.nit for n in by_code["233"].nits] == ["900123456", "800116299"]
    assert by_code["233"].nits[0].is_primary and by_code["233"].nits[0].confirmed
    assert [n.nit for n in by_code["107"].nits] == ["890903939"]
    assert by_code["999"].nits == []


async def test_an_empty_page_of_commercial_suppliers_reads_no_nits() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    page = await repo.list_commercial_suppliers("nadie", None, 1, 50)

    assert page.items == [] and len(database.statements) == 2


async def test_the_commercial_supplier_search_by_q_keeps_its_sql() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_commercial_suppliers("233", True, 1, 50)
    await repo.list_commercial_suppliers(
        None, None, 1, 50, columns=CommercialSupplierColumnFilters(nit_prefix="abc")
    )

    _, page, blank_count, _ = map(_text, database.statements)
    assert (
        "WHERE (commercial_suppliers.code = '233' OR (commercial_suppliers.name ILIKE "
        "'%' || '233' || '%' ESCAPE '/')) AND commercial_suppliers.is_active IS true "
        "ORDER BY commercial_suppliers.is_active DESC, commercial_suppliers.name, "
        "commercial_suppliers.code"
    ) in page
    assert "WHERE false" in blank_count


async def test_the_legal_supplier_column_filters_reach_the_sql() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_legal_suppliers(
        None,
        None,
        None,
        1,
        50,
        columns=LegalSupplierColumnFilters(nit_prefix="890.903-9", legal_name="Compañía nacional"),
    )

    count, page = map(_text, database.statements)
    legal = _FOLD.format("suppliers.legal_name")
    for query in (count, page):
        assert "suppliers.nit ILIKE '890903' || '%' ESCAPE '/'" in query
        assert f"{legal} LIKE '%' || 'compania' || '%' ESCAPE '/'" in query
        assert f"{legal} LIKE '%' || 'nacional' || '%' ESCAPE '/'" in query
    assert (
        "ORDER BY CASE WHEN (lower(suppliers.nit) = '890903') THEN 0 ELSE 1 END, "
        "suppliers.is_active DESC, suppliers.legal_name, suppliers.nit, suppliers.branch_id"
    ) in page


async def test_the_legal_supplier_q_nit_and_order_stay_as_before() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_legal_suppliers("pepsi", "800116299", True, 1, 50)
    await repo.list_legal_suppliers(
        None, None, None, 1, 50, columns=LegalSupplierColumnFilters(nit_prefix="ninguno")
    )

    _, page, blank_count, _ = map(_text, database.statements)
    assert (
        "WHERE (suppliers.legal_name ILIKE '%' || 'pepsi' || '%' ESCAPE '/') "
        "AND suppliers.nit = '800116299' AND suppliers.is_active IS true "
        "ORDER BY suppliers.is_active DESC, suppliers.legal_name, suppliers.nit, "
        "suppliers.branch_id"
    ) in page
    assert "WHERE false" in blank_count


async def test_the_exact_nit_filter_and_the_order_stay_as_before() -> None:
    database = _Database()
    repo = SqlAlchemyCommercialMasterRepository(database)

    await repo.list_customers(None, "800116299", None, "FOOD", "GRUPO X", None, 1, 50)

    page = _text(database.statements[1])
    assert "customers.nit = '800116299'" in page
    assert "customers.business_group = 'GRUPO X'" in page
    assert "CASE WHEN" not in page
    assert (
        "ORDER BY customers.is_active DESC, customers.legal_name, customers.nit, "
        "customers.branch_id"
    ) in page
