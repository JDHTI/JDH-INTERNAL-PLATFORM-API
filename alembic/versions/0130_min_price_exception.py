"""JDH minimum price exception (2026-12-16).

The type ``precio_minimo`` («Precio mínimo autorizado»): a JDH exception written as a price for
one SKU, without IVA, per unit or box. It brings no supplier money; the quoter and the order
validator read it as the margin of that price over the cost.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0130_min_price_exception"
down_revision: str | Sequence[str] | None = "0129_category_margin_exception"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "supplier_supports"
METHODS = "ck_supplier_supports_calc_method"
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
    "margen_minimo_categoria",
)
_AFTER = (*_BEFORE, "precio_minimo")


def _methods(methods: Sequence[str]) -> None:
    op.drop_constraint(METHODS, TABLE, type_="check")
    values = ", ".join(repr(method) for method in methods)
    op.create_check_constraint(METHODS, TABLE, f"calc_method IN ({values})")


def upgrade() -> None:
    """Allow the new type."""

    _methods(_AFTER)


def downgrade() -> None:
    """Back without minimum price exceptions (fails while one exists)."""

    _methods(_BEFORE)
