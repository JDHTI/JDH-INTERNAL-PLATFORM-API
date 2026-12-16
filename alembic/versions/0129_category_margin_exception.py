"""Margin exception by product category (2026-12-16).

A JDH margin exception for one customer on every product of a category (``products.category``):
no supplier, no SKU. Adds ``supplier_supports.product_category``, the type
``margen_minimo_categoria`` and a check that ties them together.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0129_category_margin_exception"
down_revision: str | Sequence[str] | None = "0128_threshold_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "supplier_supports"
METHODS = "ck_supplier_supports_calc_method"
CATEGORY = "ck_supplier_supports_category_exception"
_BEFORE = (
    "pct_costo",
    "pct_precio_lista",
    "valor_unidad",
    "valor_precio_lista",
    "costo_neto",
    "precio_neto",
    "puntos_margen",
    "pct_ventas",
    "margen_minimo",
)
_AFTER = (*_BEFORE, "margen_minimo_categoria")


def _methods(methods: Sequence[str]) -> None:
    op.drop_constraint(METHODS, TABLE, type_="check")
    values = ", ".join(repr(method) for method in methods)
    op.create_check_constraint(METHODS, TABLE, f"calc_method IN ({values})")


def upgrade() -> None:
    """The category column, the new type and its check."""

    op.add_column(TABLE, sa.Column("product_category", sa.Text(), nullable=True))
    _methods(_AFTER)
    op.create_check_constraint(
        CATEGORY,
        TABLE,
        "(calc_method = 'margen_minimo_categoria') = (product_category IS NOT NULL) AND "
        "(calc_method <> 'margen_minimo_categoria' OR (customer_nit IS NOT NULL AND "
        "commercial_supplier_id IS NULL AND product_sku IS NULL))",
    )
    op.create_index(
        "ix_supplier_supports_product_category",
        TABLE,
        ["product_category"],
        postgresql_where=sa.text("product_category IS NOT NULL"),
    )
    # The quotation line keeps the exception that set its minimum.
    op.add_column(
        "quotation_lines",
        sa.Column("category_exception", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    """Back without category exceptions (fails while one exists)."""

    op.drop_column("quotation_lines", "category_exception")
    op.drop_index("ix_supplier_supports_product_category", table_name=TABLE)
    op.drop_constraint(CATEGORY, TABLE, type_="check")
    _methods(_BEFORE)
    op.drop_column(TABLE, "product_category")
