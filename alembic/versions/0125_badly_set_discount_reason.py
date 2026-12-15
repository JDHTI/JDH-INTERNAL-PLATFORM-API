"""Retained orders validator: lines held for a badly set discount (2026-12-15).

``order_validation_lines.reason`` accepts ``descuento_mal_montado``: the line carries a discount
and the temporary activities of its reference are not in force on the day of the validation.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0125_badly_set_discount_reason"
down_revision: str | Sequence[str] | None = "0124_advisor_product_margins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "order_validation_lines"
_CHECK = "ck_order_validation_lines_reason"
_OLD_REASONS = (
    "cumple_con_apoyo",
    "cumple_margen_lista",
    "precio_libre",
    "margen_100_con_existencias",
    "falta_impuesto_licor",
    "acuerdo_en_revision",
    "no_cumple_acuerdo",
    "acuerdo_no_evaluable",
    "acuerdo_vencido",
    "sin_acuerdo",
    "margen_100",
    "datos_incompletos",
)
_NEW_REASONS = (*_OLD_REASONS[:5], "descuento_mal_montado", *_OLD_REASONS[5:])


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    """Allow the new reason."""

    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, _in("reason", _NEW_REASONS))


def downgrade() -> None:
    """Back to the previous reasons: a held line becomes ``acuerdo_vencido`` (its file must be
    validated again)."""

    op.execute(
        f"UPDATE {_TABLE} SET reason = 'acuerdo_vencido' WHERE reason = 'descuento_mal_montado'"
    )
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, _in("reason", _OLD_REASONS))
