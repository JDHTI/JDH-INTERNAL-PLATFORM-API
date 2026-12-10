"""Quoter: a customer quotation follows the customer (2026-12-10).

- ``status`` adds ``enviada``, ``aceptada``, ``rechazada``, ``en_correccion`` and ``finalizada``.
- ``sent_at``, ``sent_by``, ``send_count``: the last send to the customer and how many.
- ``customer_response`` (``aceptada``, ``rechazada``, ``sin_respuesta``), ``responded_at``,
  ``responded_by``, ``response_note``: the customer's answer.
- ``finished_at``, ``finished_by``: finished for good.

Existing quotations keep their status; none of them has been sent.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0115_quotation_customer_states"
down_revision: str | Sequence[str] | None = "0114_sig_formats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_STATUSES = (
    "status IN ('borrador', 'enviada', 'aceptada', 'rechazada', 'en_correccion', "
    "'finalizada', 'pendiente_validacion', 'pendiente_carga', 'cargada')"
)
_OLD_STATUSES = "status IN ('borrador', 'pendiente_validacion', 'pendiente_carga', 'cargada')"


def upgrade() -> None:
    op.drop_constraint("ck_quotations_status", "quotations", type_="check")
    op.create_check_constraint("ck_quotations_status", "quotations", _NEW_STATUSES)
    op.add_column("quotations", sa.Column("sent_at", sa.DateTime(timezone=True)))
    op.add_column("quotations", sa.Column("sent_by", sa.String(320)))
    op.add_column(
        "quotations", sa.Column("send_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.alter_column("quotations", "send_count", server_default=None)
    op.add_column("quotations", sa.Column("customer_response", sa.String(20)))
    op.create_check_constraint(
        "ck_quotations_customer_response",
        "quotations",
        "customer_response IS NULL OR customer_response IN "
        "('aceptada', 'rechazada', 'sin_respuesta')",
    )
    op.add_column("quotations", sa.Column("responded_at", sa.DateTime(timezone=True)))
    op.add_column("quotations", sa.Column("responded_by", sa.String(320)))
    op.add_column("quotations", sa.Column("response_note", sa.Text()))
    op.add_column("quotations", sa.Column("finished_at", sa.DateTime(timezone=True)))
    op.add_column("quotations", sa.Column("finished_by", sa.String(320)))


def downgrade() -> None:
    op.drop_column("quotations", "finished_by")
    op.drop_column("quotations", "finished_at")
    op.drop_column("quotations", "response_note")
    op.drop_column("quotations", "responded_by")
    op.drop_column("quotations", "responded_at")
    op.drop_constraint("ck_quotations_customer_response", "quotations", type_="check")
    op.drop_column("quotations", "customer_response")
    op.drop_column("quotations", "send_count")
    op.drop_column("quotations", "sent_by")
    op.drop_column("quotations", "sent_at")
    op.drop_constraint("ck_quotations_status", "quotations", type_="check")
    # Before this revision a quotation out with the customer was a draft.
    op.execute(
        "UPDATE quotations SET status = 'borrador' WHERE status IN "
        "('enviada', 'aceptada', 'rechazada', 'en_correccion', 'finalizada')"
    )
    op.create_check_constraint("ck_quotations_status", "quotations", _OLD_STATUSES)
