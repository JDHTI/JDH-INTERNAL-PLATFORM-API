"""Quoter: a customer quotation follows the customer (2026-12-10).

- ``status`` adds ``enviada``, ``aceptada``, ``rechazada``, ``en_correccion`` and ``finalizada``.
- ``sent_at``, ``sent_by``, ``send_count``: the last send to the customer and how many.
- ``customer_response`` (``aceptada``, ``rechazada``, ``sin_respuesta``), ``responded_at``,
  ``responded_by``, ``response_note``: the customer's answer.
- ``finished_at``, ``finished_by``: finished for good.
- ``creator_seller_codes``: the creator's own seller codes, so a coordinator reaches what their
  team made (a temporary customer's too). Existing customer quotations take the seller codes
  linked to their creator (``salesperson_links``).
- The role «Coordinador» of Comercial goes from ``read`` to ``manage`` on ``cotizador``
  (2026-12-10): it edits what its team creates, and quotes too. An administrator may change it
  back in ``/ti/administracion/permisos``.

Existing quotations keep their status; none of them has been sent.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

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
    op.add_column(
        "quotations",
        sa.Column(
            "creator_seller_codes",
            postgresql.ARRAY(sa.String(20)),
            nullable=False,
            server_default="{}",
        ),
    )
    op.alter_column("quotations", "creator_seller_codes", server_default=None)
    op.execute(
        """
        UPDATE quotations AS q
        SET creator_seller_codes = linked.codes
        FROM (
            SELECT user_id, array_agg(code ORDER BY code)::varchar(20)[] AS codes
            FROM salesperson_links
            WHERE kind = 'seller' AND user_id IS NOT NULL
            GROUP BY user_id
        ) AS linked
        WHERE q.kind = 'cotizacion' AND q.created_by_id = linked.user_id
        """
    )
    _coordinator_quoter("manage")


def _coordinator_quoter(action: str) -> None:
    """Set the action of Comercial's «Coordinador» on ``cotizador`` (only where the role has
    the key; a database without the role is left alone)."""

    op.execute(
        sa.text(
            "UPDATE area_role_permissions p SET action = :action, updated_at = now() "
            "FROM area_roles r JOIN areas a ON a.id = r.area_id "
            "WHERE p.role_id = r.id AND a.slug = 'comercial' "
            "AND lower(r.name) = 'coordinador' AND p.module = 'cotizador'"
        ).bindparams(action=action)
    )


def downgrade() -> None:
    _coordinator_quoter("read")
    op.drop_column("quotations", "creator_seller_codes")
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
