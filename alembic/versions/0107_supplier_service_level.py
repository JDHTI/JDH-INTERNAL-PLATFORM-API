"""Nivel de servicio de proveedores (Abastecimiento): the lines of the fulfilled purchase orders,
their delivery on time, reasons and original orders, and the suppliers' delivery times
(2026-12-03).

- ``supplier_sl_reasons``: the area's two catalogs («MOTIVOS NS PROVEEDORES.xlsx»): reasons of
  *incumplimiento* (delivery time) and of *faltante* (quantity), with who answers for each.
- ``supplier_sl_orders``: the purchase order headers copied from the warehouse, to find the
  original order a «Docto. referencia» names.
- ``supplier_sl_lines``: the lines of the fulfilled purchase orders with their entries, copied
  by the daily job from ``consumo.ordenes_compra_lineas`` (DWH PR #174); empty until it runs.
- ``supplier_sl_line_marks``: the reasons and the observation of a line.
- ``supplier_sl_order_corrections``: the original order typed by hand.
- ``supplier_sl_lead_times``: the days each supplier (NIT) takes in each C.O.; the area uploads
  «Tiempos de entrega Proveedor.xlsx».
- ``supplier_sl_months``: the whole months the job already copied.
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0107_supplier_service_level"
# Renumbered after the PQRSF migrations merged first (0105 involved supplier, 0106 OM V1 format):
# both branched from 0104 and master had two heads.
down_revision: str | Sequence[str] | None = "0106_pqrsf_om_v1_format"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)
_QTY = sa.Numeric(18, 4)

# «MOTIVOS NS PROVEEDORES.xlsx» (2026-12-03): reason, who answers for it.
DELAY_REASONS = (
    ("AGOTADO", "PROVEEDOR"),
    ("BAJO PEDIDO", "JDH"),
    ("BLOQUEO POR CARTERA", "JDH"),
    ("CAMBIO DE FACTURA", "PROVEEDOR"),
    ("CONSOLIDACION DE CARGA", "JDH"),
    ("DESCODIFICADO", "JDH"),
    ("DIFERENCIA EN PRECIO", "PROVEEDOR"),
    ("ENTRADA POR MEDELLIN", "COMPRAS"),
    ("INCUMPLIDO", "PROVEEDOR"),
    ("NEGOCIACION FIN DE MES", "JDH"),
    ("NO CUMPLE PEDIDO MINIMO", "JDH"),
    ("NO SE ENVIO ORDEN DE COMPRA", "JDH"),
    ("ORDEN PUBLICO", "EXTERNO"),
    ("PROMOCIONES", "JDH"),
    ("RECOGE JUAN D HOYOS", "JDH"),
    ("VIENE DE OTRO LUGAR", "PROVEEDOR"),
)
SHORTAGE_REASONS = (
    ("AGOTADO", "PROVEEDOR"),
    ("BAJO PEDIDO", "JDH"),
    ("BLOQUEO POR CARTERA", "JDH"),
    ("CAMBIO DE FACTURA", "PROVEEDOR"),
    ("CONSOLIDACION DE CARGA", "JDH"),
    ("DESCODIFICADO", "JDH"),
    ("DIFERENCIA EN PRECIO", "PROVEEDOR"),
    ("ENTRADA POR MEDELLIN", "COMPRAS"),
    ("INCUMPLIDO", "PROVEEDOR"),
    ("NO CUMPLE PEDIDO MINIMO", "JDH"),
    ("NO SE ENVIO ORDEN DE COMPRA", "JDH"),
    ("ORDEN PUBLICO", "EXTERNO"),
    ("PROMOCIONES", "JDH"),
    ("RECOGE JUAN D HOYOS", "JDH"),
    ("VIENE DE OTRO LUGAR", "PROVEEDOR"),
)


def _code(name: str) -> str:
    """``"NO CUMPLE PEDIDO MINIMO"`` → ``"no-cumple-pedido-minimo"``."""

    words = "".join(c.lower() if c.isalnum() else " " for c in name).split()
    return "-".join(words)[:80]


def upgrade() -> None:
    reasons = op.create_table(
        "supplier_sl_reasons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("responsible", sa.String(60), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('incumplimiento','faltante')", name="ck_supplier_sl_reasons_kind"
        ),
        sa.UniqueConstraint("kind", "code", name="uq_supplier_sl_reasons_kind_code"),
    )
    op.bulk_insert(
        reasons,
        [
            {
                "id": uuid4(),
                "kind": kind,
                "code": _code(name),
                "name": name,
                "responsible": responsible,
                "is_active": True,
                "sort_order": index * 10,
            }
            for kind, catalog in (("incumplimiento", DELAY_REASONS), ("faltante", SHORTAGE_REASONS))
            for index, (name, responsible) in enumerate(catalog, start=1)
        ],
    )
    op.create_table(
        "supplier_sl_orders",
        sa.Column("co", sa.Text(), primary_key=True),
        sa.Column("document", sa.Text(), primary_key=True),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("supplier_nit", sa.Text()),
        sa.Column("supplier_label", sa.Text()),
        sa.Column("reference", sa.Text()),
        sa.Column("status_code", sa.SmallInteger()),
        sa.Column("synced_at", _TS, nullable=False),
    )
    op.create_index("ix_supplier_sl_orders_document", "supplier_sl_orders", ["document"])
    op.create_table(
        "supplier_sl_lines",
        sa.Column("line_key", sa.Text(), primary_key=True),
        sa.Column("order_key", sa.Text()),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("co", sa.Text(), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("fulfilled_at", _TS),
        sa.Column("fulfilled_on", sa.Date(), nullable=False),
        sa.Column("expected_on", sa.Date()),
        sa.Column("erp_updated_at", _TS),
        sa.Column("warehouse", sa.Text()),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("supplier_label", sa.Text()),
        sa.Column("supplier_nit", sa.Text()),
        sa.Column("supplier_name", sa.Text()),
        sa.Column("qty_ordered", _QTY, nullable=False),
        sa.Column("qty_received", _QTY, nullable=False),
        sa.Column("qty_pending", _QTY, nullable=False),
        sa.Column("unit_price", _QTY, nullable=False),
        sa.Column("value_ordered", _QTY, nullable=False),
        sa.Column("value_pending", _QTY, nullable=False),
        sa.Column("reference", sa.Text()),
        sa.Column("reference_status", sa.String(10), nullable=False, server_default="none"),
        sa.Column("original_document", sa.Text()),
        sa.Column("original_co", sa.Text()),
        sa.Column("original_date", sa.Date()),
        sa.Column("first_entry_on", sa.Date()),
        sa.Column("last_entry_on", sa.Date()),
        sa.Column("entry_documents", sa.Text()),
        sa.Column("voided", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("synced_at", _TS, nullable=False),
    )
    op.create_index(
        "ix_supplier_sl_lines_fulfilled_on_co", "supplier_sl_lines", ["fulfilled_on", "co"]
    )
    op.create_index("ix_supplier_sl_lines_co_document", "supplier_sl_lines", ["co", "document"])
    op.create_index("ix_supplier_sl_lines_supplier_nit", "supplier_sl_lines", ["supplier_nit"])
    op.create_index("ix_supplier_sl_lines_sku", "supplier_sl_lines", ["sku"])
    op.create_table(
        "supplier_sl_line_marks",
        sa.Column(
            "line_key",
            sa.Text(),
            sa.ForeignKey("supplier_sl_lines.line_key", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "delay_reason_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("supplier_sl_reasons.id", ondelete="RESTRICT"),
        ),
        sa.Column("delay_by", sa.String(320)),
        sa.Column("delay_at", _TS),
        sa.Column(
            "shortage_reason_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("supplier_sl_reasons.id", ondelete="RESTRICT"),
        ),
        sa.Column("shortage_by", sa.String(320)),
        sa.Column("shortage_at", _TS),
        sa.Column("note", sa.Text()),
        sa.Column("note_by", sa.String(320)),
        sa.Column("note_at", _TS),
    )
    op.create_index(
        "ix_supplier_sl_line_marks_delay_reason_id", "supplier_sl_line_marks", ["delay_reason_id"]
    )
    op.create_index(
        "ix_supplier_sl_line_marks_shortage_reason_id",
        "supplier_sl_line_marks",
        ["shortage_reason_id"],
    )
    op.create_table(
        "supplier_sl_order_corrections",
        sa.Column("co", sa.Text(), primary_key=True),
        sa.Column("document", sa.Text(), primary_key=True),
        sa.Column("original_co", sa.Text(), nullable=False),
        sa.Column("original_document", sa.Text(), nullable=False),
        sa.Column("original_date", sa.Date(), nullable=False),
        sa.Column("corrected_by", sa.String(320), nullable=False),
        sa.Column("corrected_at", _TS, nullable=False),
    )
    op.create_table(
        "supplier_sl_lead_times",
        sa.Column("co", sa.Text(), primary_key=True),
        sa.Column("nit", sa.Text(), primary_key=True),
        sa.Column("supplier_name", sa.Text()),
        sa.Column("days", sa.Integer()),
        sa.Column("delivery_type", sa.String(12)),
        sa.Column("updated_by", sa.String(320)),
        sa.Column("updated_at", _TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("days IS NULL OR days >= 0", name="ck_supplier_sl_lead_times_days"),
    )
    op.create_index("ix_supplier_sl_lead_times_nit", "supplier_sl_lead_times", ["nit"])
    op.create_table(
        "supplier_sl_months",
        sa.Column("period", sa.Date(), primary_key=True),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("loaded_at", _TS, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("supplier_sl_months")
    op.drop_index("ix_supplier_sl_lead_times_nit", table_name="supplier_sl_lead_times")
    op.drop_table("supplier_sl_lead_times")
    op.drop_table("supplier_sl_order_corrections")
    op.drop_index(
        "ix_supplier_sl_line_marks_shortage_reason_id", table_name="supplier_sl_line_marks"
    )
    op.drop_index("ix_supplier_sl_line_marks_delay_reason_id", table_name="supplier_sl_line_marks")
    op.drop_table("supplier_sl_line_marks")
    for index in (
        "ix_supplier_sl_lines_sku",
        "ix_supplier_sl_lines_supplier_nit",
        "ix_supplier_sl_lines_co_document",
        "ix_supplier_sl_lines_fulfilled_on_co",
    ):
        op.drop_index(index, table_name="supplier_sl_lines")
    op.drop_table("supplier_sl_lines")
    op.drop_index("ix_supplier_sl_orders_document", table_name="supplier_sl_orders")
    op.drop_table("supplier_sl_orders")
    op.drop_table("supplier_sl_reasons")
