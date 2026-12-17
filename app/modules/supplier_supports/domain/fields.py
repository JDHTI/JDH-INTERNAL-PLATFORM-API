"""Field catalog of a support: one description shared by the creation form, the bulk template
and the bulk file reader, so the three never drift apart.

``aliases`` are extra spellings of the header a supplier may send; headers are matched folded
(lower-case ASCII, single spaces), so accents and case do not matter.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.modules.supplier_supports.domain import vocabulary

# How a value is typed in the form and read from a file.
TEXT, SKU, NIT, DATE, NUMBER, FRACTION, CHOICE, LIST, FLAG = (
    "text",
    "sku",
    "nit",
    "date",
    "number",
    "fraction",
    "choice",
    "list",
    "flag",
)

# The bulk template's own column for the price of a «Precio mínimo autorizado» (not a field of
# the support: the load writes it to ``supplier_value``).
BULK_PRICE_FIELD = "authorized_price"

GROUP_IDENTITY = "Identidad"
GROUP_SCOPE = "Alcance"
GROUP_BENEFIT = "Beneficio"
GROUP_REFERENCE = "Referencia"
GROUP_CONDITIONS = "Condiciones"
GROUP_VALIDITY = "Vigencia"
GROUP_SETTLEMENT = "Liquidación"
GROUP_TRACE = "Trazabilidad"


@dataclass(frozen=True)
class FieldSpec:
    """One field a person can fill for a support."""

    name: str
    label: str
    group: str
    type: str
    aliases: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    help: str = ""
    # Whether the bulk template carries a column for it.
    in_template: bool = True
    max_length: int | None = None
    # Whether the short general template (the default download) carries it.
    core: bool = False
    # Whether ``form-schema`` lists it (the creation form has its own control otherwise).
    in_form: bool = True


FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "supplier_code",
        "Cod. Proveedor",
        GROUP_IDENTITY,
        TEXT,
        ("codigo proveedor", "cod proveedor", "proveedor codigo"),
        help="Código del proveedor comercial. Puede omitirse si se elige en la carga.",
        max_length=20,
    ),
    FieldSpec(
        "kind",
        "Clase apoyo",
        GROUP_IDENTITY,
        CHOICE,
        ("clase de apoyo", "clase", "tipo"),
        vocabulary.KINDS,
        "Apoyo táctico, Actividad descuento temporal o Excepción margen JDH. En la carga, si "
        "falta: excepción con margen mínimo, táctico si hay NIT y actividad si no.",
        core=True,
    ),
    FieldSpec(
        "funding",
        "Quién financia",
        GROUP_IDENTITY,
        CHOICE,
        ("financia", "financiador", "fuente"),
        vocabulary.FUNDINGS,
        "Quién asume el apoyo. Por defecto: proveedor.",
    ),
    FieldSpec(
        "program",
        "Programa",
        GROUP_IDENTITY,
        TEXT,
        ("nombre actividad", "actividad", "campana", "nombre programa"),
        max_length=200,
    ),
    FieldSpec(
        "external_ref",
        "Referencia externa",
        GROUP_IDENTITY,
        TEXT,
        ("ref externa", "consecutivo proveedor", "no apoyo", "n acuerdo", "no acuerdo"),
        help="Número o código con el que el proveedor identifica el apoyo (acuerdo).",
        max_length=200,
    ),
    FieldSpec(
        "customer_nit",
        "NIT Cliente",
        GROUP_SCOPE,
        NIT,
        ("nit", "nit cliente", "nit del cliente"),
        help="Sin dígito de verificación. Vacío = todos los clientes.",
        max_length=30,
        core=True,
    ),
    FieldSpec(
        "customer_branch_id",
        "Sucursal",
        GROUP_SCOPE,
        TEXT,
        ("sucursal cliente", "id sucursal"),
        help="Solo esa sucursal del cliente. Vacío = todas.",
        max_length=20,
        core=True,
    ),
    FieldSpec(
        "customer_name",
        "Cliente",
        GROUP_SCOPE,
        TEXT,
        ("razon social", "nombre cliente"),
        help="Se completa desde el maestro de clientes si se deja vacío.",
        max_length=300,
        core=True,
    ),
    FieldSpec(
        "customer_group",
        "Grupo Empresarial",
        GROUP_SCOPE,
        TEXT,
        ("grupo cliente", "grupo"),
        help="Nombre del grupo empresarial: crea un apoyo por cada cliente activo del grupo "
        "(sin NIT).",
        max_length=200,
        core=True,
    ),
    FieldSpec(
        "product_sku",
        "SKU JDH",
        GROUP_SCOPE,
        SKU,
        ("referencia jdh", "sku jdh", "ref jdh", "ref. jdh", "referencia", "sku"),
        help="Referencia (SKU) del maestro de productos. Vacío = todo el portafolio.",
        max_length=50,
        core=True,
    ),
    FieldSpec(
        "supplier_sku",
        "SKU Proveedor",
        GROUP_SCOPE,
        SKU,
        ("referencia proveedor", "sku proveedor", "ref proveedor", "codigo proveedor sku", "ref"),
        help="Se toma del maestro de productos con el SKU JDH. Solo si no hay SKU JDH, se usa "
        "para encontrarlo. No es parte de la llave.",
        max_length=100,
        core=True,
    ),
    FieldSpec("brand", "Marca", GROUP_SCOPE, TEXT, max_length=100),
    # Only the margin exception by category (2026-12-16); created by hand, not by file.
    FieldSpec(
        "product_category",
        "Categoría del producto",
        GROUP_SCOPE,
        TEXT,
        help="Una categoría del maestro de productos (solo la excepción margen por categoría).",
        in_template=False,
        max_length=200,
    ),
    FieldSpec(
        "regionals",
        "Regional",
        GROUP_SCOPE,
        LIST,
        ("regionales", "c o", "centro de operacion"),
        help="Varias separadas por coma, barra o punto y coma. TODOS = sin restricción.",
        core=True,
    ),
    FieldSpec(
        "business_units",
        "Unidad Negocio",
        GROUP_SCOPE,
        LIST,
        ("unidad de negocio", "unidades de negocio", "un", "u n"),
        help="Varias separadas por coma o barra. TODOS = sin restricción.",
        core=True,
    ),
    FieldSpec(
        "channels",
        "Canal",
        GROUP_SCOPE,
        LIST,
        ("canales",),
        help="Varios separados por coma o barra. TODOS = sin restricción.",
        core=True,
    ),
    FieldSpec("warehouse", "Bodega", GROUP_SCOPE, TEXT, max_length=50, core=True),
    FieldSpec(
        "promo_warehouses",
        "Bodega promocional",
        GROUP_SCOPE,
        FLAG,
        ("bodegas promocionales", "incluir bodegas promocionales", "aplica en promocion"),
        ("Sí", "No"),
        "Sí = el apoyo también aplica en las bodegas promocionales (grupo 23); No = no hay "
        "doble apoyo sobre un producto en promoción. Vacía = el valor elegido para la carga "
        "(No si no se eligió).",
        in_form=False,
    ),
    FieldSpec(
        "calc_method",
        "Tipo apoyo",
        GROUP_BENEFIT,
        CHOICE,
        (
            "tipo de apoyo",
            "metodo",
            "metodo calculo",
            "metodo de calculo",
            "base del apoyo",
        ),
        vocabulary.CALC_METHODS,
        "Cómo se lee el valor del apoyo: "
        + ", ".join(vocabulary.CALC_METHOD_LABELS.values())
        + " (o su código).",
        core=True,
    ),
    FieldSpec(
        "supplier_value",
        "Valor apoyo",
        GROUP_BENEFIT,
        NUMBER,
        (
            "valor apoyo proveedor",
            "valor proveedor",
            "apoyo",
            "% apoyo",
            "% dcto",
            "descuento",
            "costo apoyado",
        ),
        help="Porcentaje (5 %, 0,05 o 5) o dinero, según el tipo de apoyo. En el % Margen "
        "Garantizado es el margen garantizado óptimo, en puntos: 18 = 18 %. En el Precio "
        "mínimo autorizado, el precio va en la columna Precio mínimo autorizado JDH.",
        core=True,
    ),
    FieldSpec(
        "jdh_pct",
        "% Apoyo JDH",
        GROUP_BENEFIT,
        FRACTION,
        ("apoyo jdh", "% jdh", "descuento jdh", "% dcto jdh"),
        help="Descuento que pone JDH, aparte del proveedor. Si se deja vacío al actualizar, "
        "se conserva el aprobado.",
    ),
    FieldSpec(
        "supported_margin_pct",
        "Excepción margen mínimo autorizado JDH",
        GROUP_BENEFIT,
        FRACTION,
        (
            "margen apoyado",
            "margen autorizado",
            "margen minimo apoyado",
            "margen apoyado autorizado",
            "excepcion margen minimo",
            "margen minimo autorizado jdh",
        ),
        help="Obligatorio con Tipo apoyo Margen mínimo autorizado: es su margen mínimo "
        "autorizado. No va en el Precio mínimo autorizado. En los demás tipos es opcional y "
        "da el Precio Apoyado Mínimo = (costo − apoyo) / (1 − margen). "
        "En puntos, entre 0 y 99,99: 15 = 15 %. Un archivo anterior que trae aquí el margen "
        "garantizado de un % Margen Garantizado se sigue leyendo.",
        core=True,
    ),
    # The price of a «Precio mínimo autorizado», only in the bulk template (2026-12-17): the
    # load moves it to ``supplier_value``, which is where the support keeps it. The form asks
    # it as that type's «Valor apoyo».
    FieldSpec(
        BULK_PRICE_FIELD,
        "Precio mínimo autorizado JDH",
        GROUP_BENEFIT,
        NUMBER,
        ("precio minimo autorizado", "precio minimo autorizado jdh", "precio autorizado"),
        help="Obligatorio con Tipo apoyo Precio mínimo autorizado: el precio más bajo al que se "
        "puede vender la referencia, en pesos y sin IVA, por la Unidad valor (Unidad o Caja). "
        "Solo va en ese tipo. Un archivo anterior que trae el precio en Valor apoyo se sigue "
        "leyendo.",
        core=True,
        in_form=False,
    ),
    FieldSpec(
        "value_unit",
        "Unidad valor",
        GROUP_BENEFIT,
        CHOICE,
        ("unidad del valor", "unidad del costo", "unidad", "unidad costo", "costo por"),
        vocabulary.VALUE_UNITS,
        "Unidad, Caja o Kg: un valor en pesos por caja se divide por la unidad de empaque del "
        "maestro de productos (vacía = 1). Obligatoria al crear, salvo en el Margen mínimo "
        "autorizado y el Margen mínimo por categoría.",
        core=True,
    ),
    # The % Margen Garantizado's guaranteed margin. Since 2026-12-10 it is written as the
    # «Valor apoyo» (one value column for every type) and kept equal to it; its own column is
    # only read from older files.
    FieldSpec(
        "target_margin_pct",
        "Margen garantizado óptimo",
        GROUP_BENEFIT,
        FRACTION,
        (
            "margen garantizado",
            "margen objetivo",
            "margen optimo",
            "% margen optimo",
            "% margen garantizado",
            "margen garantizado optimo",
        ),
        help="Con % Margen Garantizado va en «Valor apoyo»: el margen con el apoyo que el "
        "proveedor garantiza al precio apoyado. Esta columna se sigue leyendo en archivos "
        "anteriores. En puntos, entre 0 y 99,99: 18 = 18 %.",
    ),
    FieldSpec(
        "supplier_min_margin_pct",
        "Margen mínimo garantizado proveedor",
        GROUP_BENEFIT,
        FRACTION,
        (
            "margen minimo proveedor",
            "margen minimo garantizado",
            "margen minimo garantizado proveedor",
            "excepcion margen proveedor",
            "minimo garantizado proveedor",
        ),
        help="Opcional, solo con % Margen Garantizado. Vacío = el «Mínimo apoyado por "
        "proveedor» del Ajuste de criterios (13 % hoy). Es el margen mínimo de la línea en "
        "cotización, liberación de pedidos y actualización de listas, y el margen sin apoyo "
        "del precio apoyado = costo / (1 − margen); el proveedor pone $ Apoyo = costo − precio "
        "apoyado × (1 − margen garantizado óptimo). En puntos: 0,5 = 0,5 %, -5 = -5 %. Puede "
        "ser 0 o negativo y debe ser menor que el margen garantizado óptimo. Bajarlo para un "
        "cliente se pide como solicitud de margen proveedor. Distinto de la Excepción margen "
        "mínimo autorizado JDH, que es rentabilidad que pierde JDH.",
        core=True,
    ),
    FieldSpec(
        "min_margin_pct",
        "Margen Mínimo",
        GROUP_BENEFIT,
        FRACTION,
        ("margen minimo autorizado", "margen min pedido autorizado"),
        help="Solo con Tipo de apoyo = Margen mínimo: el margen de pedido autorizado.",
    ),
    FieldSpec("list_margin_pct", "Margen Lista", GROUP_BENEFIT, FRACTION, ("margen lista 1",)),
    FieldSpec(
        "pack_factor",
        "Factor de empaque",
        GROUP_REFERENCE,
        NUMBER,
        ("factor u e", "u e", "unidades por caja", "empaque", "factor"),
        help="Unidades por caja. Si falta, se toma del maestro de productos.",
    ),
    FieldSpec(
        "reference_cost",
        "Costo Referencia",
        GROUP_REFERENCE,
        NUMBER,
        ("costo", "costo regular", "costo caja", "costo und"),
    ),
    FieldSpec(
        "reference_list_price",
        "Precio Lista Referencia",
        GROUP_REFERENCE,
        NUMBER,
        ("precio lista", "precio lista sin iva", "pvp", "lista"),
    ),
    FieldSpec(
        "reference_date",
        "Fecha Referencia",
        GROUP_REFERENCE,
        DATE,
        ("fecha costo", "fecha lista"),
    ),
    FieldSpec(
        "min_quantity",
        "Cantidad Mínima",
        GROUP_CONDITIONS,
        NUMBER,
        ("minimo", "cantidad minima compra"),
    ),
    FieldSpec(
        "committed_volume",
        "Volumen Comprometido",
        GROUP_CONDITIONS,
        NUMBER,
        ("volumen", "volumen compromiso"),
    ),
    FieldSpec("budget_amount", "Presupuesto", GROUP_CONDITIONS, NUMBER, ("presupuesto valor",)),
    FieldSpec(
        "budget_units",
        "Presupuesto Unidades",
        GROUP_CONDITIONS,
        NUMBER,
        ("unidades presupuesto",),
    ),
    FieldSpec("units_used", "Unidades Usadas", GROUP_CONDITIONS, NUMBER, ("consumo",)),
    FieldSpec(
        "stock_quantity",
        "Inventario",
        GROUP_CONDITIONS,
        NUMBER,
        ("stock", "cantidad inventario"),
    ),
    FieldSpec(
        "conditions",
        "Condiciones",
        GROUP_CONDITIONS,
        TEXT,
        ("condicion", "condiciones comerciales"),
        max_length=2000,
    ),
    FieldSpec(
        "valid_from",
        "Fecha Inicio",
        GROUP_VALIDITY,
        DATE,
        ("vigencia inicial", "fecha inicial", "vigencia desde", "inicio", "desde"),
        help="dd/mm/aaaa o aaaa-mm-dd. Forma parte de la llave del apoyo (proveedor, cliente, "
        "SKU JDH, alcance y fecha inicio).",
        core=True,
    ),
    FieldSpec(
        "valid_to",
        "Fecha Fin",
        GROUP_VALIDITY,
        DATE,
        ("vigencia final", "fecha final", "vigencia hasta", "fin", "hasta"),
        help="INDEFINIDO o UFN = sin fecha final.",
        core=True,
    ),
    FieldSpec(
        "end_condition",
        "Condición de fin",
        GROUP_VALIDITY,
        TEXT,
        ("hasta nivelar costo",),
        max_length=300,
    ),
    FieldSpec(
        "settlement_method",
        "Forma de liquidación",
        GROUP_SETTLEMENT,
        CHOICE,
        ("liquidacion", "metodo liquidacion", "forma de cobro", "metodologia cobro"),
        vocabulary.SETTLEMENTS,
    ),
    FieldSpec(
        "settlement_frequency",
        "Frecuencia de liquidación",
        GROUP_SETTLEMENT,
        TEXT,
        ("frecuencia",),
        max_length=100,
    ),
    FieldSpec(
        "authorized_by",
        "Autorizado por",
        GROUP_TRACE,
        TEXT,
        ("autoriza", "autorizado"),
        max_length=200,
    ),
    FieldSpec(
        "supplier_contact",
        "Contacto Proveedor",
        GROUP_TRACE,
        TEXT,
        ("contacto", "asesor proveedor"),
        max_length=200,
    ),
    FieldSpec(
        "sales_rep",
        "Vendedor",
        GROUP_TRACE,
        TEXT,
        ("ejecutivo", "ejecutivo comercial"),
        max_length=200,
    ),
    FieldSpec(
        "notes",
        "Observaciones",
        GROUP_TRACE,
        TEXT,
        ("observacion", "notas", "comentarios", "obervaciones"),
        help="Solo en la descarga con datos: el motivo de una Validación No.",
        max_length=2000,
    ),
)

# Rules v2: the order of the creation form and of the template (BI, 2026-11-17); the other
# fields follow in their catalog order.
_ORDER = (
    "kind",
    "calc_method",
    "supplier_value",
    "value_unit",
    "supported_margin_pct",
    BULK_PRICE_FIELD,
    "target_margin_pct",
    "supplier_min_margin_pct",
    "valid_from",
    "valid_to",
    "customer_nit",
    "customer_name",
    "customer_branch_id",
    "customer_group",
    "product_sku",
    "supplier_sku",
    "product_category",
    "regionals",
    "business_units",
    "channels",
    "warehouse",
    "promo_warehouses",
)
FIELD_SPECS = tuple(
    sorted(
        FIELD_SPECS,
        key=lambda spec: _ORDER.index(spec.name) if spec.name in _ORDER else len(_ORDER),
    )
)

FIELDS: dict[str, FieldSpec] = {spec.name: spec for spec in FIELD_SPECS}

# Calc methods whose ``supplier_value`` is a fraction of something (typed as a percentage).
PERCENT_METHODS = ("pct_costo", "pct_precio_lista", "puntos_margen", "pct_ventas", "precio_neto")
FRACTION_FIELDS = tuple(spec.name for spec in FIELD_SPECS if spec.type == FRACTION)


@dataclass(frozen=True)
class MethodRule:
    """What a calc method asks for and how its value is read."""

    value_kind: str  # percent | money | none
    requires: tuple[str, ...]
    shows: tuple[str, ...]
    help: str = ""
    # What the «Valor apoyo» is in this type, when it is not plain support money or percent.
    value_label: str | None = None


_COMMON = ("reference_cost", "reference_list_price", "pack_factor", "value_unit")

METHOD_RULES: dict[str, MethodRule] = {
    "pct_costo": MethodRule(
        "percent",
        ("supplier_value",),
        _COMMON,
        "$ Apoyo = costo × %. Precio apoyado sugerido = precio lista − $ Apoyo.",
    ),
    "pct_precio_lista": MethodRule(
        "percent",
        ("supplier_value",),
        _COMMON,
        "$ Apoyo = precio lista × % (el valor absoluto se resta al costo). Precio apoyado "
        "sugerido = precio lista − $ Apoyo.",
    ),
    "valor_unidad": MethodRule(
        "money",
        ("supplier_value",),
        _COMMON,
        "$ Apoyo en costo, por unidad o por caja (la caja se divide por la unidad de empaque).",
    ),
    "valor_precio_lista": MethodRule(
        "money",
        ("supplier_value",),
        _COMMON,
        "$ Apoyo que se descuenta del precio lista, por unidad o por caja.",
    ),
    "costo_neto": MethodRule(
        "money",
        ("supplier_value",),
        _COMMON,
        "$ Costo apoyado pactado: $ Apoyo = costo − costo apoyado.",
    ),
    # The value is the guaranteed optimal margin (2026-12-10); the supplier's minimum is
    # optional (without it, the general «Mínimo apoyado por proveedor», 13 %).
    "precio_neto": MethodRule(
        "percent",
        ("supplier_value",),
        (
            "reference_cost",
            "reference_list_price",
            "pack_factor",
            "value_unit",
            "supplier_min_margin_pct",
        ),
        "% Margen Garantizado: el valor es el margen garantizado óptimo. Precio apoyado = "
        "costo / (1 − margen mínimo); $ Apoyo = costo − precio apoyado × (1 − margen "
        "garantizado óptimo). El margen mínimo es el «Margen mínimo garantizado proveedor» "
        "del apoyo o, si se deja vacío, el «Mínimo apoyado por proveedor» del Ajuste de "
        "criterios (13 % hoy); es el margen mínimo en cotización, liberación de pedidos y "
        "actualización de listas. Un mínimo más bajo para un cliente se pide como solicitud "
        "de margen proveedor (puede ser 0 o negativo).",
        "Margen garantizado óptimo",
    ),
    "puntos_margen": MethodRule(
        "percent",
        ("supplier_value",),
        ("list_margin_pct",),
        "Puntos de margen que se restan al margen lista.",
    ),
    "pct_ventas": MethodRule(
        "percent", ("supplier_value",), (), "Rebate sobre ventas; se liquida por periodo."
    ),
    # The exception's margin is written in «Excepción margen mínimo autorizado JDH», the one JDH
    # margin the form and the template show; min_margin_pct is still accepted (kept equal).
    "margen_minimo": MethodRule(
        "none",
        ("supported_margin_pct",),
        ("supported_margin_pct",),
        "Excepción margen JDH: no usa valor del proveedor; el margen mínimo autorizado es "
        "obligatorio.",
    ),
    # 2026-12-16: one customer (NIT) and a product category, no supplier and no SKU. The NIT is
    # required but not in ``shows``: a field in some type's ``shows`` is hidden by the form in
    # every type that does not list it, and the NIT goes with every type.
    "margen_minimo_categoria": MethodRule(
        "none",
        ("supported_margin_pct", "product_category", "customer_nit"),
        ("supported_margin_pct", "product_category"),
        "Excepción margen JDH por categoría: para un cliente, en todos los productos de una "
        "categoría, sin proveedor ni referencia. Es el margen mínimo de esos productos; el "
        "óptimo sigue siendo el del apoyo que aplique o, sin apoyo, el margen de lista.",
    ),
    # 2026-12-16: the money version of «Margen mínimo autorizado», for one SKU.
    "precio_minimo": MethodRule(
        "money",
        ("supplier_value", "product_sku"),
        ("pack_factor", "value_unit"),
        "Excepción JDH en precio: el precio más bajo al que se puede vender esa referencia, "
        "sin IVA, por unidad o por caja. No usa plata del proveedor. Es el precio mínimo de la "
        "línea; el óptimo sigue siendo el precio de lista.",
        "Precio mínimo autorizado",
    ),
}
# A support of any type may carry a JDH margin exception, and the creation form asks it with
# every type (Daniel, 2026-12-07); before, only the Excepción margen JDH showed it.
JDH_EXCEPTION_FIELD = "supported_margin_pct"
# A «Precio mínimo autorizado» is itself the exception, in pesos: no JDH margin besides.
METHOD_RULES = {
    name: (
        rule
        if name == vocabulary.PRICE_FLOOR_METHOD
        else replace(rule, shows=tuple(dict.fromkeys((*rule.shows, JDH_EXCEPTION_FIELD))))
    )
    for name, rule in METHOD_RULES.items()
}


# Required in every support: the form asks them and the bulk load rejects a row without them
# (it deduces the class only for a file with no Clase apoyo column).
REQUIRED_ALWAYS = ("kind", "calc_method")
# Required when a support is created, by hand or by a bulk-load row that creates it
# (2026-11-20); a row that updates keeps the stored value. The types with no money are exempt.
REQUIRED_ON_CREATE = ("value_unit",)
UNIT_EXEMPT_METHODS = ("margen_minimo", "margen_minimo_categoria")


def required_on_create(method: str) -> tuple[str, ...]:
    """What the creation form must ask for a calc method, on top of its ``requires``."""

    return () if method in UNIT_EXEMPT_METHODS else REQUIRED_ON_CREATE


def active_methods() -> tuple[str, ...]:
    """The calc methods of the classes that are still created, in their order."""

    return tuple(dict.fromkeys(m for ms in vocabulary.METHODS_BY_KIND.values() for m in ms))


# Types created only by hand, never by the bulk template (2026-12-16).
FORM_ONLY_METHODS = (vocabulary.CATEGORY_METHOD,)


def bulk_methods() -> tuple[str, ...]:
    """The active calc methods the bulk template offers (the form-only ones left out)."""

    return tuple(method for method in active_methods() if method not in FORM_ONLY_METHODS)


# What a type requires in the bulk template when it differs from the form: the price of a
# «Precio mínimo autorizado» has its own column there (2026-12-17).
BULK_REQUIRES = {
    vocabulary.PRICE_FLOOR_METHOD: tuple(
        BULK_PRICE_FIELD if name == "supplier_value" else name
        for name in METHOD_RULES[vocabulary.PRICE_FLOOR_METHOD].requires
    ),
}


def methods_requiring() -> dict[str, tuple[str, ...]]:
    """``field -> bulk calc methods that require it`` (from :data:`METHOD_RULES`)."""

    found: dict[str, list[str]] = {}
    for method in bulk_methods():
        for name in BULK_REQUIRES.get(method, METHOD_RULES[method].requires):
            found.setdefault(name, []).append(method)
    return {name: tuple(methods) for name, methods in found.items()}


def form_schema() -> dict[str, object]:
    """Fields (grouped, typed, with choices) and the rules of each calc method."""

    return {
        "fields": [
            {
                "name": spec.name,
                "label": spec.label,
                "group": spec.group,
                "type": spec.type,
                "choices": list(spec.choices),
                "help": spec.help,
                "max_length": spec.max_length,
            }
            for spec in FIELD_SPECS
            if spec.in_form
        ],
        "methods": {
            name: {
                "value_kind": rule.value_kind,
                "requires": list(rule.requires),
                # On top of ``requires``, only when creating by hand (``value_unit``).
                "requires_on_create": list(required_on_create(name)),
                "shows": list(rule.shows),
                "help": rule.help,
                "value_label": rule.value_label,
            }
            for name, rule in METHOD_RULES.items()
        },
        "required_always": list(REQUIRED_ALWAYS),
        # How each calc method reads in the general template's "Tipo de apoyo" column.
        "calc_method_labels": dict(vocabulary.CALC_METHOD_LABELS),
        "tiers": {"threshold_types": list(vocabulary.THRESHOLD_TYPES), "max": 20},
    }


__all__ = [
    "BULK_PRICE_FIELD",
    "BULK_REQUIRES",
    "FIELDS",
    "FIELD_SPECS",
    "FRACTION_FIELDS",
    "METHOD_RULES",
    "PERCENT_METHODS",
    "REQUIRED_ALWAYS",
    "FieldSpec",
    "active_methods",
    "form_schema",
    "methods_requiring",
]
