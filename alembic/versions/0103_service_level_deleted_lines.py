"""Nivel de servicio: out with the lines deleted from the orders in SIESA (2026-12-03).

``consumo.pedidos_venta_lineas`` keeps the lines a user deleted from an order (the staging of
t431 never removes rows), with line state 0 to 3, nothing dispatched and everything pending. A
fulfilled order has none in SIESA, so the job now reads only the lines in state 4. Since the
full load of t431 of 2026-08-30 they pile up (September 905, October 1,885, November 1,963 by
order month) and made 35-45 % of the pending value.

The copy keeps no line state, so the months from June 2026 are forgotten: the job reads them
again whole with the new filter, and a line it no longer gets goes away (or, with a reason,
stays voided and out of every figure). One run does it (five months, six per run); the months
inside the 45-day window are read every day anyway. The ABCD ranks again.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0103_service_level_deleted_lines"
down_revision: str | Sequence[str] | None = "0102_service_level_fulfilled_on"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM service_level_months WHERE period >= DATE '2026-06-01'")
    op.execute("DELETE FROM service_level_classes")
    op.execute("DELETE FROM service_level_class_runs")


def downgrade() -> None:
    """Nothing to restore: the job copies the forgotten months again."""
