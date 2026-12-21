"""The column filters of the customer and supplier masters compile for PostgreSQL and say what
they should, and the filters that already existed keep their SQL (no database: the statements
are captured, as in ``test_products_sql``)."""

from __future__ import annotations

from sqlalchemy import func, or_, select

from app.modules.commercial_masters.domain.entities import (
    CustomerColumnFilters,
    nit_search_prefix,
)
from app.modules.commercial_masters.infrastructure.models import CustomerModel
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
