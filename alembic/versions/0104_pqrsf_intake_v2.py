"""PQRSF intake v2: every area, a classification by what happened, and the internal form.

- **Areas.** Cartera, Tesorería, Contabilidad, Gestión Humana, Mercadeo and TI join the
  dependencies; Food Market is switched off (its cases keep it). ``asks_responsible`` marks
  the areas whose requests name a responsible on the form (Comercial).
- **Classification.** Subjects group what the requester saw and each cause names the area
  that attends it (handling damage goes to Abastecimiento, cross contamination to
  Distribución…). Existing codes are updated in place so cases keep their classification;
  the ones that no longer apply are switched off. The catalog is provisional until Calidad
  validates it, and stays editable as data.
- **Expiry date.** Optional on a product line; ``pqrsf_causes.requires_expiry`` marks the
  causes that need it (expired, short date).
- **Internal form.** ``pqrsf_request_types.channel`` says where a type is offered: the public
  form or the intranet. «Producto o servicio no conforme» (SNC) is internal only; its cases
  have origin ``internal_form``.
- **Requests.** The data-treatment policy accepted (when and which page), who submitted an
  internal request, and the responsible picked on the form.
"""

import importlib.util
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0104_pqrsf_intake_v2"
down_revision: str | Sequence[str] | None = "0103_service_level_deleted_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)

# code, name, SIG process (action plans), asks_responsible; in display order.
_DEPENDENCIES = (
    ("comercial", "Comercial", "COM", True),
    ("distribucion", "Distribución", "DIS", False),
    ("almacenamiento", "Almacenamiento", "ALM", False),
    ("abastecimiento", "Abastecimiento", "ABA", False),
    ("calidad", "Calidad", "CAL", False),
    ("cartera", "Cartera", "ADM", False),
    ("tesoreria", "Tesorería", "ADM", False),
    ("contabilidad", "Contabilidad", "ADM", False),
    ("gestion_humana", "Gestión Humana", "HUM", False),
    ("mercadeo", "Mercadeo", "COM", False),
    ("ti", "TI", "ADM", False),
)
_RETIRED_DEPENDENCIES = ("food_market",)

_SNC = {
    "code": "snc",
    "name": "Producto o servicio no conforme",
    "description": "Novedad de un producto o servicio que reporta el equipo JDH.",
    "prefix": "SNC",
    "sla_days": 15,
}

_CLAIMS = ["queja", "reclamo", "snc"]
_PETITION = ["peticion"]

# Cause flags: (requires_product, allows_product, requires_expiry)
_PRODUCT = (True, True, False)
_PRODUCT_EXPIRY = (True, True, True)
_MAY_PRODUCT = (False, True, False)
_NO_PRODUCT = (False, False, False)

# (code, name, description, request types, fallback area, is_other, causes)
# cause: (code, name, area, route, product flags, is_other)
_SUBJECTS = (
    (
        "calidad_producto",
        "Calidad del producto",
        "Una falla de fábrica: sabor, olor, contaminación, empaque o especificación.",
        _CLAIMS,
        "calidad",
        False,
        (
            (
                "organoleptico",
                "Color, olor, sabor o textura diferentes",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "contaminacion_biologica",
                "Contaminación biológica (larvas, gusanos, hongos, gorgojo)",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "contaminacion_fisica",
                "Objetos extraños (piedras, plástico, pelos, metal)",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "desviacion_microbiologica",
                "Desviación microbiológica o fisicoquímica",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "empaque_defectuoso",
                "Empaque de fábrica débil, mal sellado o inflado",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "averiado_calidad",
                "Fuera de especificación (gramaje, tamaño, corte)",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            (
                "rotulado_incompleto",
                "Etiqueta o rótulo incompleto (sin lote, registro o fecha)",
                "calidad",
                "supplier",
                _PRODUCT,
                False,
            ),
            ("otro_calidad_producto", "Otro", "calidad", "none", _MAY_PRODUCT, True),
        ),
    ),
    (
        "fechas_producto",
        "Fechas del producto",
        "Producto vencido o con fecha de vencimiento corta.",
        _CLAIMS,
        "almacenamiento",
        False,
        (
            ("vencido", "Producto vencido", "almacenamiento", "internal", _PRODUCT_EXPIRY, False),
            (
                "corta_fecha",
                "Producto con fecha corta",
                "almacenamiento",
                "internal",
                _PRODUCT_EXPIRY,
                False,
            ),
            ("otro_fechas_producto", "Otro", "almacenamiento", "none", _MAY_PRODUCT, True),
        ),
    ),
    (
        "dano_operacion",
        "Daño en la manipulación o el transporte",
        "El producto llegó golpeado, roto o contaminado por cómo se movió.",
        _CLAIMS,
        "abastecimiento",
        False,
        (
            (
                "averiado_manipulacion",
                "Averiado por manipulación (aplastado, roto, abollado)",
                "abastecimiento",
                "internal",
                _PRODUCT,
                False,
            ),
            (
                "contaminacion_cruzada",
                "Contaminación cruzada (químicos con alimentos)",
                "distribucion",
                "internal",
                _PRODUCT,
                False,
            ),
            (
                "cadena_frio",
                "Temperatura o cadena de frío inadecuada",
                "distribucion",
                "internal",
                _PRODUCT,
                False,
            ),
            ("otro_dano_operacion", "Otro", "abastecimiento", "none", _MAY_PRODUCT, True),
        ),
    ),
    (
        "entrega",
        "Pedido y entrega",
        "Lo que llegó no corresponde al pedido, o llegó fuera de tiempo.",
        _CLAIMS,
        "distribucion",
        False,
        (
            (
                "producto_trocado",
                "Llegó un producto diferente (trocado)",
                "almacenamiento",
                "internal",
                _PRODUCT,
                False,
            ),
            (
                "faltante",
                "Faltó producto (pedido incompleto)",
                "almacenamiento",
                "internal",
                _PRODUCT,
                False,
            ),
            ("error_cargue", "Error en el cargue", "almacenamiento", "internal", _PRODUCT, False),
            (
                "producto_no_solicitado",
                "Producto no solicitado",
                "comercial",
                "internal",
                _PRODUCT,
                False,
            ),
            (
                "entrega_tardia",
                "Entrega fuera del horario o del día acordado",
                "distribucion",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_entrega", "Otro", "distribucion", "none", _MAY_PRODUCT, True),
        ),
    ),
    (
        "presentacion_personal",
        "Transporte y personal de entrega",
        "Higiene del vehículo, y presentación o actitud de quien entrega.",
        _CLAIMS,
        "distribucion",
        False,
        (
            (
                "vehiculo_higiene",
                "Vehículo o canastillas sin higiene",
                "distribucion",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "sin_epp",
                "Personal sin elementos de protección o sin carné de manipulación",
                "distribucion",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "presentacion_inadecuada",
                "Presentación o higiene inadecuada del personal",
                "distribucion",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "actitud_conductor",
                "Actitud del conductor o del auxiliar",
                "distribucion",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_presentacion_personal", "Otro", "distribucion", "none", _NO_PRODUCT, True),
        ),
    ),
    (
        "servicio_cliente",
        "Atención y servicio",
        "La atención de nuestro equipo comercial.",
        _CLAIMS,
        "comercial",
        False,
        (
            (
                "actitud_servicio",
                "Actitud del asesor o ejecutivo",
                "comercial",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "sin_respuesta",
                "Sin respuesta o sin seguimiento",
                "comercial",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "promociones",
                "Promociones o material publicitario",
                "mercadeo",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_servicio_cliente", "Otro", "comercial", "none", _NO_PRODUCT, True),
        ),
    ),
    (
        "facturacion",
        "Facturación",
        "Errores de precio, cantidad o datos en la factura.",
        _CLAIMS,
        "comercial",
        False,
        (
            (
                "precio_diferente",
                "Precio diferente al pactado",
                "comercial",
                "internal",
                _MAY_PRODUCT,
                False,
            ),
            (
                "facturado_no_corresponde",
                "La cantidad o el producto facturado no corresponde",
                "comercial",
                "internal",
                _MAY_PRODUCT,
                False,
            ),
            (
                "datos_factura",
                "Datos de la factura incorrectos (NIT, razón social)",
                "contabilidad",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "factura_electronica",
                "No recibí la factura electrónica",
                "ti",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_facturacion", "Otro", "comercial", "none", _NO_PRODUCT, True),
        ),
    ),
    (
        "cartera_pagos",
        "Cartera y pagos",
        "Cobros, pagos, notas crédito y devoluciones de dinero.",
        _CLAIMS,
        "cartera",
        False,
        (
            (
                "cobro_incorrecto",
                "Cobro o estado de cuenta incorrecto",
                "cartera",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("pago_no_aplicado", "Pago no aplicado", "cartera", "internal", _NO_PRODUCT, False),
            (
                "devolucion_dinero",
                "Nota crédito o devolución de dinero pendiente",
                "tesoreria",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            (
                "retenciones",
                "Retenciones o certificados tributarios",
                "contabilidad",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_cartera_pagos", "Otro", "cartera", "none", _NO_PRODUCT, True),
        ),
    ),
    (
        "seguridad",
        "Seguridad",
        "Un riesgo o incidente de seguridad en una entrega o una visita.",
        _CLAIMS,
        "gestion_humana",
        False,
        (
            (
                "riesgo_seguridad",
                "Incidente o riesgo de seguridad",
                "gestion_humana",
                "internal",
                _NO_PRODUCT,
                False,
            ),
            ("otro_seguridad", "Otro", "gestion_humana", "none", _NO_PRODUCT, True),
        ),
    ),
    (
        "documentos_producto",
        "Documentos del producto",
        "Documentos que faltan o no corresponden al producto.",
        _CLAIMS,
        "calidad",
        False,
        (
            (
                "documento_faltante",
                "Documento faltante o incorrecto",
                "calidad",
                "none",
                _MAY_PRODUCT,
                False,
            ),
            ("otro_documentos_producto", "Otro", "calidad", "none", _MAY_PRODUCT, True),
        ),
    ),
    ("otro_novedad", "Otro", "Una novedad que no está en la lista.", _CLAIMS, "calidad", True, ()),
    ("visita", "Visita", "Agendar una visita a una sede de JDH.", _PETITION, "calidad", False, ()),
    ("auditoria", "Auditoría", "Programar una auditoría a JDH.", _PETITION, "calidad", False, ()),
    (
        "certificado_tributario",
        "Certificado tributario o paz y salvo",
        "Certificados de retención, paz y salvo o estados de cuenta.",
        _PETITION,
        "contabilidad",
        False,
        (),
    ),
    (
        "actualizacion_datos",
        "Actualización de datos del cliente",
        "Cambiar la razón social, la dirección o los contactos.",
        _PETITION,
        "cartera",
        False,
        (),
    ),
    ("otro_peticion", "Otro", "Otra solicitud.", _PETITION, "calidad", True, ()),
)


def _seed_id(kind: str, key: str):
    return uuid5(NAMESPACE_URL, f"https://jdh.com.co/pqrsf/{kind}/{key}")


def _upsert_dependencies(connection) -> dict[str, object]:
    for position, (code, name, process, asks) in enumerate(_DEPENDENCIES, start=1):
        connection.execute(
            sa.text(
                "INSERT INTO pqrsf_dependencies "
                "(id, code, name, sort_order, is_active, process_code, asks_responsible) "
                "VALUES (:id, :code, :name, :sort, true, :process, :asks) "
                "ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, "
                "sort_order = EXCLUDED.sort_order, is_active = true, "
                "process_code = COALESCE(pqrsf_dependencies.process_code, EXCLUDED.process_code), "
                "asks_responsible = EXCLUDED.asks_responsible, updated_at = now()"
            ),
            {
                "id": _seed_id("dependencies", code),
                "code": code,
                "name": name,
                "sort": position * 10,
                "process": process,
                "asks": asks,
            },
        )
    connection.execute(
        sa.text(
            "UPDATE pqrsf_dependencies SET is_active = false, sort_order = 999, updated_at = now() "
            "WHERE code = ANY(:codes)"
        ),
        {"codes": list(_RETIRED_DEPENDENCIES)},
    )
    return dict(connection.execute(sa.text("SELECT code, id FROM pqrsf_dependencies")).all())


def _apply_catalog(connection, subjects, dependencies, flags_column: bool) -> None:
    """Upsert subjects and causes by code; anything else is switched off."""

    subject_codes, cause_codes = [], []
    for position, (code, name, description, types, area, is_other, causes) in enumerate(
        subjects, start=1
    ):
        subject_codes.append(code)
        subject_id = connection.execute(
            sa.text(
                "INSERT INTO pqrsf_subjects (id, code, name, description, request_type_codes, "
                "dependency_id, is_other, sort_order, is_active) "
                "VALUES (:id, :code, :name, :description, :types, :dependency, :other, :sort, "
                "true) ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, "
                "description = EXCLUDED.description, "
                "request_type_codes = EXCLUDED.request_type_codes, "
                "dependency_id = EXCLUDED.dependency_id, is_other = EXCLUDED.is_other, "
                "sort_order = EXCLUDED.sort_order, is_active = true, updated_at = now() "
                "RETURNING id"
            ),
            {
                "id": _seed_id("subjects", code),
                "code": code,
                "name": name,
                "description": description,
                "types": list(types),
                "dependency": dependencies.get(area),
                "other": is_other,
                "sort": position,
            },
        ).scalar_one()
        for order, cause in enumerate(causes, start=1):
            cause_code, cause_name, cause_area, route, flags, cause_other = cause
            requires, allows, expiry = flags
            cause_codes.append(cause_code)
            values = {
                "id": _seed_id("causes", cause_code),
                "subject": subject_id,
                "code": cause_code,
                "name": cause_name,
                "dependency": dependencies.get(cause_area),
                "route": route,
                "requires": requires,
                "allows": allows,
                "other": cause_other,
                "sort": order,
                "expiry": expiry,
            }
            expiry_insert = ", requires_expiry" if flags_column else ""
            expiry_value = ", :expiry" if flags_column else ""
            expiry_update = ", requires_expiry = EXCLUDED.requires_expiry" if flags_column else ""
            connection.execute(
                sa.text(
                    "INSERT INTO pqrsf_causes (id, subject_id, code, name, dependency_id, route, "
                    f"requires_product, allows_product, is_other, sort_order, is_active"
                    f"{expiry_insert}) VALUES (:id, :subject, :code, :name, :dependency, :route, "
                    f":requires, :allows, :other, :sort, true{expiry_value}) "
                    "ON CONFLICT (code) DO UPDATE SET subject_id = EXCLUDED.subject_id, "
                    "name = EXCLUDED.name, dependency_id = EXCLUDED.dependency_id, "
                    "route = EXCLUDED.route, requires_product = EXCLUDED.requires_product, "
                    "allows_product = EXCLUDED.allows_product, is_other = EXCLUDED.is_other, "
                    f"sort_order = EXCLUDED.sort_order, is_active = true{expiry_update}, "
                    "updated_at = now()"
                ),
                values,
            )
    connection.execute(
        sa.text(
            "UPDATE pqrsf_causes SET is_active = false, updated_at = now() "
            "WHERE NOT (code = ANY(:codes)) AND is_active"
        ),
        {"codes": cause_codes},
    )
    connection.execute(
        sa.text(
            "UPDATE pqrsf_subjects SET is_active = false, updated_at = now() "
            "WHERE NOT (code = ANY(:codes)) AND is_active"
        ),
        {"codes": subject_codes},
    )


def upgrade() -> None:
    """Add the columns, the internal type, the areas and the new classification."""

    connection = op.get_bind()
    op.add_column(
        "pqrsf_dependencies",
        sa.Column("asks_responsible", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "pqrsf_causes",
        sa.Column("requires_expiry", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "pqrsf_request_types",
        sa.Column("channel", sa.String(10), nullable=False, server_default="public"),
    )
    op.create_check_constraint(
        "ck_pqrsf_request_types_channel", "pqrsf_request_types", "channel IN ('public', 'internal')"
    )
    op.alter_column("pqrsf_case_products", "expiry_date", existing_type=sa.Date(), nullable=True)
    op.add_column(
        "pqrsf_requests", sa.Column("data_policy_accepted_at", sa.DateTime(timezone=True))
    )
    op.add_column("pqrsf_requests", sa.Column("data_policy_url", sa.String(300)))
    op.add_column(
        "pqrsf_requests",
        sa.Column("channel", sa.String(10), nullable=False, server_default="public"),
    )
    # Users live in the identity module: referenced by id, as the cases do.
    op.add_column("pqrsf_requests", sa.Column("submitted_by_user_id", _UUID))
    op.add_column("pqrsf_requests", sa.Column("responsible_code", sa.String(40)))
    op.add_column("pqrsf_requests", sa.Column("responsible_name", sa.String(200)))
    op.add_column("pqrsf_requests", sa.Column("responsible_email", sa.String(320)))
    op.drop_constraint("ck_pqrsf_cases_origin", "pqrsf_cases", type_="check")
    op.create_check_constraint(
        "ck_pqrsf_cases_origin",
        "pqrsf_cases",
        "origin IN ('public_form', 'internal', 'import', 'email', 'internal_form')",
    )
    op.drop_constraint("ck_pqrsf_cases_sales_executive_source", "pqrsf_cases", type_="check")
    op.create_check_constraint(
        "ck_pqrsf_cases_sales_executive_source",
        "pqrsf_cases",
        "sales_executive_source IS NULL "
        "OR sales_executive_source IN ('invoice', 'internal', 'manual', 'form')",
    )

    now = datetime.now(UTC)
    connection.execute(
        sa.text(
            "INSERT INTO pqrsf_request_types (id, code, name, description, asks_area, "
            "allows_document_request, allows_attachments, is_active, prefix, "
            "requires_follow_up, sla_days, handling, channel, created_at, updated_at) "
            "VALUES (:id, :code, :name, :description, true, false, true, true, :prefix, true, "
            ":sla, 'case', 'internal', :now, :now) ON CONFLICT (code) DO NOTHING"
        ),
        {
            "id": uuid5(NAMESPACE_URL, f"https://jdh.com.co/pqrsf/types/{_SNC['code']}"),
            "code": _SNC["code"],
            "name": _SNC["name"],
            "description": _SNC["description"],
            "prefix": _SNC["prefix"],
            "sla": _SNC["sla_days"],
            "now": now,
        },
    )

    dependencies = _upsert_dependencies(connection)
    _apply_catalog(connection, _SUBJECTS, dependencies, flags_column=True)


def _previous_subjects():
    """The catalog of ``0024_pqrsf_classification``, to put back on downgrade."""

    path = Path(__file__).with_name("0024_pqrsf_classification.py")
    spec = importlib.util.spec_from_file_location("_pqrsf_classification_0024", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    subjects = []
    for code, name, description, types, area, is_other, causes in module._SUBJECTS:
        subjects.append(
            (
                code,
                name,
                description,
                types,
                area,
                is_other,
                tuple(
                    (c, n, a, r, (req, allows, False), other)
                    for c, n, a, r, req, allows, other in causes
                ),
            )
        )
    return subjects


def downgrade() -> None:
    """Put back the previous catalog and drop the new columns.

    Internal-form cases become ``internal``; the SNC type and the new areas stay, switched
    off, because cases may point at them. Product lines without an expiry date get the
    delivery date of their case (or today) so the column can be required again.
    """

    connection = op.get_bind()
    connection.execute(
        sa.text("UPDATE pqrsf_cases SET origin = 'internal' WHERE origin = 'internal_form'")
    )
    connection.execute(
        sa.text(
            "UPDATE pqrsf_cases SET sales_executive_source = 'manual' "
            "WHERE sales_executive_source = 'form'"
        )
    )
    connection.execute(
        sa.text(
            "UPDATE pqrsf_case_products p SET expiry_date = COALESCE(c.delivery_date, "
            "CURRENT_DATE) FROM pqrsf_cases c WHERE c.id = p.case_id AND p.expiry_date IS NULL"
        )
    )
    connection.execute(
        sa.text("UPDATE pqrsf_request_types SET is_active = false WHERE code = 'snc'")
    )
    dependencies = dict(
        connection.execute(sa.text("SELECT code, id FROM pqrsf_dependencies")).all()
    )
    _apply_catalog(connection, _previous_subjects(), dependencies, flags_column=False)
    new_codes = [code for code, *_ in _DEPENDENCIES[5:]]
    connection.execute(
        sa.text("UPDATE pqrsf_dependencies SET is_active = false WHERE code = ANY(:codes)"),
        {"codes": new_codes},
    )
    connection.execute(
        sa.text("UPDATE pqrsf_dependencies SET is_active = true WHERE code = ANY(:codes)"),
        {"codes": list(_RETIRED_DEPENDENCIES)},
    )

    op.drop_constraint("ck_pqrsf_cases_sales_executive_source", "pqrsf_cases", type_="check")
    op.create_check_constraint(
        "ck_pqrsf_cases_sales_executive_source",
        "pqrsf_cases",
        "sales_executive_source IS NULL "
        "OR sales_executive_source IN ('invoice', 'internal', 'manual')",
    )
    op.drop_constraint("ck_pqrsf_cases_origin", "pqrsf_cases", type_="check")
    op.create_check_constraint(
        "ck_pqrsf_cases_origin",
        "pqrsf_cases",
        "origin IN ('public_form', 'internal', 'import', 'email')",
    )
    for column in (
        "responsible_email",
        "responsible_name",
        "responsible_code",
        "submitted_by_user_id",
        "channel",
        "data_policy_url",
        "data_policy_accepted_at",
    ):
        op.drop_column("pqrsf_requests", column)
    op.alter_column("pqrsf_case_products", "expiry_date", existing_type=sa.Date(), nullable=False)
    op.drop_constraint("ck_pqrsf_request_types_channel", "pqrsf_request_types", type_="check")
    op.drop_column("pqrsf_request_types", "channel")
    op.drop_column("pqrsf_causes", "requires_expiry")
    op.drop_column("pqrsf_dependencies", "asks_responsible")
