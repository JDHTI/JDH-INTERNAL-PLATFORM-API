"""The rules of the retained orders validator, written for the people who use it.

One source for the public «Reglas» page: the values come from the policy in force, so the page
never says 18 % while the system applies another number.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.modules.order_validation.domain.entities import OrderPolicy

# What a rule does to a line or an order.
RELEASES = "libera"
HOLDS = "retiene"
WARNS = "alerta"
INFORMS = "informa"


@dataclass(frozen=True)
class Rule:
    """One rule as people read it."""

    code: str
    title: str
    description: str
    effect: str
    parameters: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Section:
    """A group of rules (lines, order, approvals...)."""

    code: str
    title: str
    rules: tuple[Rule, ...]


def _points(value: Decimal) -> str:
    return f"{value * 100:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def catalog(policy: OrderPolicy) -> tuple[Section, ...]:
    """Every rule the validator applies, in the order they are applied."""

    below = _points(policy.max_points_below_target)
    minimum = _points(policy.tolerance_min_order_margin)
    lines = policy.tolerance_max_lines
    return (
        Section(
            "linea",
            "Cómo se decide cada línea",
            (
                Rule(
                    "margen_referencia",
                    "Margen de referencia por canal",
                    "Cada línea se compara con el margen del producto para su canal: Mayoristas "
                    "y Distribuidores, Subdistribuidor y Salsamentarias usan el margen "
                    "mayoristas; cualquier otro canal, el margen lista 1. El canal es el del "
                    "archivo o, si no lo trae, el del cliente en el maestro.",
                    INFORMS,
                ),
                Rule(
                    "apoyos_aplicables",
                    "Qué apoyos aplican",
                    "Del mismo proveedor, activos (no anulados ni desactivados), vigentes en la "
                    "fecha del pedido y con el alcance de la línea: cliente, referencia, bodega, "
                    "canal, regional y unidad de negocio (vacío = todos). Las actividades "
                    "temporales se miden contra el día en que se valida el archivo, no contra la "
                    "fecha del pedido: al volver a validar se leen otra vez. Las condiciones "
                    "especiales del libro no se aplican.",
                    INFORMS,
                ),
                Rule(
                    "descuento_mal_montado",
                    "Retenido por descuento mal montado",
                    "Si la línea trae descuento y la referencia tiene una actividad temporal en el "
                    "maestro que todavía no empieza el día de la validación (y ninguna vigente), "
                    "la línea queda pendiente aunque otro apoyo la haga cumplir, y el pedido no "
                    "se libera por su margen; solo una persona puede aprobarlo.",
                    HOLDS,
                ),
                Rule(
                    "actividad_vencida",
                    "Actividad temporal vencida",
                    "Si la actividad temporal de la referencia terminó antes del día de la "
                    "validación, la referencia es un producto normal: la actividad no se mira y "
                    "la línea se decide con su margen y sus otros apoyos. Si trae descuento, es "
                    "del cliente y se resalta como «Actividad vencida».",
                    INFORMS,
                ),
                Rule(
                    "descuento_cliente",
                    "Descuento al cliente",
                    "Si la línea trae descuento y la referencia no tiene actividades temporales en "
                    "el maestro, el descuento se le dio al cliente: no se recompone con nada. El "
                    "margen del archivo ya viene después del descuento (SIESA margina sobre el "
                    "precio neto), así que la línea se evalúa con él.",
                    INFORMS,
                ),
                Rule(
                    "costo_bodega",
                    "Costo promedio de la bodega",
                    "Cada línea muestra el costo promedio del producto en la bodega por la que "
                    "entró el pedido, con sus existencias, tomados del inventario de SIESA del día "
                    "en que se validó. Es el costo con el que SIESA margina. Si el costo que "
                    "implica el archivo (precio menos el descuento, al margen del archivo) se "
                    "aleja más de 1 % de ese costo, la línea lo advierte; solo informa.",
                    INFORMS,
                ),
                Rule(
                    "margen_100_con_existencias",
                    "Margen 100 % con existencias",
                    "Una línea con margen 100 % cuyo producto tiene existencias en la bodega del "
                    "pedido queda lista para liberación. No cuenta en el margen del pedido.",
                    RELEASES,
                ),
                Rule(
                    "margen_100",
                    "Margen 100 % sin existencias, revisar",
                    "Una línea con margen 100 % sin existencias en la bodega del pedido no trae "
                    "costo: queda pendiente con «Margen 100 %, revisar» en el detalle, no cuenta "
                    "en el margen del pedido y el pedido no se libera por sus líneas ni por su "
                    "margen; solo con aprobación manual. Inflaría el margen acumulado y dejaría "
                    "pasar pedidos que no deben pasar.",
                    HOLDS,
                ),
                Rule(
                    "precio_libre",
                    "Costo 0 o 1: precio libre",
                    "Si el costo promedio del producto en la bodega del pedido es 0 o 1, no se "
                    "valida el precio de venta: la línea queda lista con cualquier precio y no "
                    "cuenta en el margen del pedido.",
                    RELEASES,
                ),
                Rule(
                    "datos_incompletos",
                    "Datos incompletos",
                    "Una línea sin proveedor, precio o margen queda pendiente: no se puede "
                    "evaluar.",
                    HOLDS,
                ),
                Rule(
                    "falta_impuesto_licor",
                    "Productos de licor sin impuesto",
                    "Un producto con impuesto al consumo de licor debe traerlo en la línea "
                    "(columna Vlr. imp. IMPTOLIC). Si falta, la línea queda pendiente aunque "
                    "cumpla el margen o el apoyo, y el pedido no se libera por su margen; solo "
                    "una persona puede aprobarlo.",
                    HOLDS,
                ),
                Rule(
                    "cumple_con_apoyo",
                    "Cumple con el apoyo",
                    "La línea queda lista si un apoyo activo que la cubre lleva su margen al "
                    "objetivo pactado (o, si el apoyo no trae objetivo, al margen del producto "
                    "para el canal). Si hay varios, se muestra el de mayor holgura.",
                    RELEASES,
                ),
                Rule(
                    "cumple_margen_lista",
                    "Cumple el margen del producto",
                    "Sin apoyo que se cumpla, la línea queda lista si su margen ya alcanza el "
                    "margen del producto para el canal. Desde el 2026-12-21 el margen del producto "
                    "y el objetivo propio de un apoyo se cumplen con el umbral de negociación de "
                    "Ajuste de criterios (1 punto: con 17 %, desde 16 %), como en el Cotizador; "
                    "los mínimos JDH, el % Margen Garantizado y la excepción por categoría no lo "
                    "usan.",
                    RELEASES,
                ),
                Rule(
                    "pendientes",
                    "Pendientes de validación",
                    "Queda pendiente la línea con un apoyo en revisión, vencido en la fecha del "
                    "pedido o no evaluable por pedido (rebates sobre ventas), la que no cumple su "
                    "apoyo y la que no tiene apoyo y no alcanza el margen del producto.",
                    HOLDS,
                ),
            ),
        ),
        Section(
            "pedido",
            "Cómo se decide el pedido",
            (
                Rule(
                    "margen_pedido",
                    "Margen del pedido con apoyos",
                    "El margen del pedido es el promedio de los márgenes de sus líneas ponderado "
                    "por su venta neta (precio × (1 − descuento) × cantidad), y cada línea "
                    "cuenta con su apoyo cuando un apoyo activo con dinero la decidió: una línea "
                    "al 1 % que el apoyo lleva al 22 % suma como 22 %. No cuentan las líneas sin "
                    "precio, cantidad o margen, las de margen 100 % ni las de precio libre. El "
                    "objetivo del pedido se pondera igual.",
                    INFORMS,
                ),
                Rule(
                    "lineas",
                    "Todas las líneas listas",
                    "Un pedido cuyas líneas están todas listas queda listo para liberación.",
                    RELEASES,
                ),
                Rule(
                    "margen",
                    "Margen del pedido y umbral del pedido",
                    "Un pedido pendiente solo por margen se libera si su margen más el umbral del "
                    "archivo alcanza su objetivo. El umbral (0 a 20 puntos, por defecto 0) se suma "
                    "al margen del pedido cuando el archivo lo aplica al pedido; si lo aplica a "
                    "cada ítem, el pedido se compara con su margen solo.",
                    RELEASES,
                    {"umbral": "lo fija cada archivo", "alcance": "pedido"},
                ),
                Rule(
                    "umbral_item",
                    "Umbral por ítem",
                    "Si el archivo aplica el umbral a cada ítem (en vez de al pedido), un pedido "
                    "pendiente solo por margen se libera cuando cada línea por debajo de su "
                    "objetivo lo alcanza con su margen (con su apoyo) más el umbral. Una línea a "
                    f"más de {below} puntos de su objetivo sigue necesitando a una persona. La "
                    "línea conserva su estado; se marca como cubierta por el umbral.",
                    RELEASES,
                    {"umbral": "lo fija cada archivo", "alcance": "item", "puntos_maximos": below},
                ),
                Rule(
                    "tolerancia",
                    f"Tolerancia de {lines} líneas",
                    f"Un pedido con margen de {minimum} % o más se libera aunque tenga hasta "
                    f"{lines} líneas por debajo de su objetivo, si ninguna está a más de {below} "
                    f"puntos de él (ejemplo: objetivo 12 %, línea al 8 %, pedido al {minimum} % "
                    "o más: pasa).",
                    RELEASES,
                    {
                        "margen_minimo_pedido": f"{minimum} %",
                        "lineas_maximas": str(lines),
                        "puntos_maximos": below,
                    },
                ),
                Rule(
                    "bajo_objetivo",
                    f"Línea a más de {below} puntos de su objetivo",
                    f"Si una línea está a más de {below} puntos por debajo de su margen objetivo "
                    "(con su apoyo), queda en alerta y el pedido no se libera por su margen, ni "
                    "por el umbral ni por la tolerancia. Solo una persona puede aprobarlo.",
                    WARNS,
                    {"puntos_maximos": below},
                ),
                Rule(
                    "no_rescatables",
                    "Lo que el margen no rescata",
                    "El margen del pedido no libera un pedido con una línea pendiente por otra "
                    "razón (datos incompletos, apoyo en revisión, vencido o no evaluable), sin "
                    "margen de referencia, sin el impuesto al licor, con un descuento mal montado "
                    "o con margen 100 % sin existencias.",
                    HOLDS,
                ),
            ),
        ),
        Section(
            "aprobacion",
            "Aprobación manual",
            (
                Rule(
                    "manual",
                    "Aprobación manual",
                    "Quien gestiona puede liberar a mano pedidos pendientes, todos o ninguno, con "
                    "una nota opcional. La aprobación es del pedido: sus líneas conservan su "
                    "motivo, y volver a validar el archivo la conserva. Es la única forma de "
                    "liberar un pedido con un producto en margen 100 % sin existencias.",
                    RELEASES,
                ),
            ),
        ),
    )


__all__ = ["Rule", "Section", "catalog"]
