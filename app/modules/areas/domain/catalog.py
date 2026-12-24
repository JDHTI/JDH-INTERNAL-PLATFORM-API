"""Modules of the workspace that an area role can grant, and the two actions.

``read`` lets a person look and download; ``manage`` lets them create, edit, approve
and configure, and implies ``read``. The wildcard ``*`` covers every module of the
area (what the area's leader role holds). Record rules (a case assigned to you, a
quotation you made) stay inside each module.

Mirrors the module catalog of the UI (``areas.config.ts``), limited to the modules
with an API. A module may live in several areas with a different meaning of
``manage`` (``cotizador``: comercial quotes, BI validates). Platform administration
(users, areas, the permissions panel) is not a module: an area role must never grant
it, so it stays on the global role.

Where a module is switched on is data (``area_modules``): the catalog's
``area_slugs`` are only the default for an area without a row for that module, so an
administrator turns any module on or off in any area without a deploy.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core.errors import InvalidInputError

READ = "read"
MANAGE = "manage"
ACTIONS = (READ, MANAGE)
WILDCARD = "*"
# Every area has a document manager; it is granted per area like any other module.
EVERY_AREA = "*"


@dataclass(frozen=True)
class Module:
    """A grantable part of the workspace."""

    key: str
    label: str
    # Areas where the module is on by default; ``("*",)`` means every area.
    area_slugs: tuple[str, ...]
    description: str = ""
    # Whether switching it on in an area takes settings (which masters, for ``maestros``).
    configurable: bool = False
    # Only its default areas may have it: an administrator cannot switch it on elsewhere.
    locked: bool = False
    # Areas that may never have it, whatever is stored: the panel refuses to switch it on there
    # and a stored row or grant stops counting (the increase costs are not for Comercial).
    excluded_areas: tuple[str, ...] = ()
    # Every member of an area where it is on reads it, whatever their role (2026-12-18):
    # the roles only decide ``manage``.
    member_read: bool = False

    def in_area(self, area_slug: str) -> bool:
        """Whether the module is on by default in the area."""

        return EVERY_AREA in self.area_slugs or area_slug in self.area_slugs

    def allowed_in(self, area_slug: str) -> bool:
        """Whether the module may be switched on in the area.

        A locked module, only in its own areas; no module in an area it excludes.

        Args:
            area_slug (str): Area slug.

        Returns:
            bool: ``True`` when an administrator may switch it on there.
        """

        if area_slug in self.excluded_areas:
            return False
        return not self.locked or self.in_area(area_slug)


@dataclass(frozen=True)
class AreaModule:
    """An administrator's choice for one module in one area (a row of ``area_modules``)."""

    is_enabled: bool
    config: Mapping[str, Any] = field(default_factory=dict)


# Area slug -> module key -> the stored choice. Missing means the catalog default.
ModuleOverrides = Mapping[str, Mapping[str, AreaModule]]
MASTERS_MODULE = "maestros"


@dataclass(frozen=True)
class GeneralMaster:
    """A master the ``maestros`` module lists in an area's menu, each with its own page."""

    slug: str
    label: str
    description: str


# The standard of general masters (2026-11-24): the four BI sees in its dropdown, in menu
# order. An area's ``maestros`` settings choose among these, and a new master is added here.
# The DWH views of ``/masters`` (centros de costo, equipos, ...) are no longer offered to areas.
GENERAL_MASTERS: tuple[GeneralMaster, ...] = (
    GeneralMaster(
        "proveedores-comerciales",
        "Proveedores comerciales",
        "Proveedores con los que se negocia, con sus productos y los NIT que los respaldan",
    ),
    GeneralMaster(
        "proveedores-legales",
        "Proveedores legales",
        "Terceros proveedores a quienes se les factura y paga, una fila por sucursal",
    ),
    GeneralMaster(
        "clientes",
        "Clientes",
        "Clientes con su canal, unidad de negocio y vendedor, una fila por sucursal",
    ),
    GeneralMaster(
        "productos",
        "Productos",
        "Catálogo de productos con su proveedor comercial, marca, clasificación y márgenes",
    ),
)
GENERAL_MASTER_SLUGS = tuple(master.slug for master in GENERAL_MASTERS)

MODULES: tuple[Module, ...] = (
    Module("documentos", "Gestor documental", (EVERY_AREA,), "Carpetas y documentos del área"),
    Module(
        "rutas-formacion",
        "Rutas de formación",
        (EVERY_AREA,),
        "Rutas de formación del área por rol, con asistencia y evaluación",
    ),
    # The general manager of the training routes (2026-11-30): every area's routes, their
    # assignments and reports. On only in TI at first; an administrator switches it on in
    # another area (Gestión Humana, for instance) from the panel.
    Module(
        "gestion-formacion",
        "Gestión de formación",
        ("ti",),
        "Rutas de formación de todas las áreas: crear, editar, asignar y reporte",
    ),
    Module("proyectos", "Proyectos", ("ti",), "Proyectos, épicas y tareas"),
    Module("monitoreo", "Tablero general y aplicativos", ("ti",), "Estado de los aplicativos"),
    Module("datawarehouse", "Datawarehouse", ("ti",), "Cargas y frescura del DWH"),
    Module("pqrsf", "PQRSF", ("calidad",), "Peticiones, quejas, reclamos y sugerencias"),
    Module(
        "planes-accion",
        "Planes de acción",
        ("calidad",),
        "Acciones correctivas, preventivas y de mejora del SIG (P.04.F.02)",
    ),
    # Formatos del SIG (SST, 2026-12-10; Ambiental, 2026-12-24): the SIG's sheets filled from the
    # phone. Each format belongs to one area; Ambiental's are only seen from Ambiental.
    # ``read`` sees the formats, the inspections and their files and downloads the original
    # sheet; ``manage`` registers inspections. Turn it on in another area so its people register
    # SST's (the forklift operators).
    Module(
        "formatos",
        "Formatos",
        ("sst", "ambiental"),
        "Formatos del SIG del área: registro desde el celular, histórico y Excel",
    ),
    # ``manage`` keeps the original sheet of each version in the document manager, imports the
    # historical workbooks and voids inspections (the coordinators of SST and Ambiental).
    Module(
        "gestion-formatos",
        "Gestión de formatos",
        ("sst", "ambiental"),
        "Excel original de cada versión, carga de históricos y anulación de inspecciones",
    ),
    Module("cotizador", "Cotizador", ("comercial", "bi", "call-center"), "Cotizaciones a clientes"),
    # A permission without a screen of its own (2026-11-23): ``manage`` makes a director of
    # Comercial, who sees every customer, support and customer quotation, and edits only their
    # own quotations. Coordinators need no key: their SIESA supervisor link gives the team.
    Module(
        "comercial-director",
        "Director comercial",
        ("comercial",),
        "Ve todas las cotizaciones, clientes y apoyos de Comercial",
        locked=True,
    ),
    # Delegación de clientes (2026-12-21): who covers whom. ``read`` sees the classifications,
    # the people and their delegated salespeople; ``manage`` changes them. Comercial's
    # directors (``comercial-director``) manage it too.
    Module(
        "delegacion-clientes",
        "Delegación de clientes",
        ("bi", "comercial"),
        "Clasificación de usuarios (supernumerarios, reemplazos, call center) y vendedores "
        "asignados con vigencia",
    ),
    Module(
        "actualizacion-listas",
        "Actualización de listas",
        ("bi",),
        "Actualizaciones de listas de precios vigentes de SIESA",
    ),
    Module(
        "listas-principales",
        "Listas principales",
        ("bi",),
        "Listas generales, mayoristas y Market de SIESA, e impuesto licor; solo BI",
        locked=True,
    ),
    # A permission without a screen of its own: ``manage`` validates the items of the main
    # lists and the liquor tax changes, and loads them in SIESA (BI's analysts and leader).
    Module(
        "validacion-listas",
        "Validación de listas principales",
        ("bi",),
        "Valida los ítems de las listas principales y los carga en SIESA",
        locked=True,
    ),
    # A permission without a screen of its own: ``manage`` changes the liquor tax of every
    # list and generates its SIESA files at once, with no validation (a few collaborators).
    Module(
        "impuesto-licor",
        "Impuesto licor",
        ("bi",),
        "Cambia el impuesto licor de todas las listas y genera su plano para SIESA",
        locked=True,
    ),
    Module(
        "validador-pedidos",
        "Validador de pedidos",
        ("bi", "comercial"),
        "Pedidos retenidos contra el maestro de apoyos",
    ),
    Module("apoyos", "Maestro de apoyos", ("bi", "comercial"), "Apoyos de proveedores"),
    # Renamed «Excepciones de margen» on 2026-11-26; the key stays so grants keep working.
    Module(
        "solicitudes-apoyos",
        "Excepciones de margen",
        ("comercial", "bi"),
        "Excepciones de margen mínimo que Comercial pide a BI",
    ),
    # Gestión comercial (2026-11-26): what the ERP does not hold about the sales force.
    # ``manage`` fills the budget; closing a month is for the leaders of BI and Comercial.
    Module(
        "presupuesto-comercial",
        "Presupuesto comercial",
        ("bi", "comercial"),
        "Venta, margen y clientes por vendedor contra su presupuesto; cierre del mes",
    ),
    # Read only. Every member reads it (2026-12-21): what each one sees is their sales scope.
    Module(
        "seguimiento-ventas",
        "Seguimiento de ventas",
        ("bi", "comercial"),
        "La venta del mes por cliente, proveedor y producto contra el año anterior, y el avance "
        "del presupuesto; cada persona ve los vendedores de su alcance",
        member_read=True,
    ),
    # ``manage`` uploads the rep master to the DWH (dwh-platform), moved from the supplier
    # platform; ``read`` downloads the template and sees the uploads.
    Module(
        "maestro-vendedores",
        "Maestro de vendedores",
        ("bi",),
        "Equipo, regional, unidad de negocio y coordinador de cada vendedor (carga al DWH)",
    ),
    # A permission without a screen of its own: ``manage`` approves or rejects the internal
    # support requests asked from a customer quotation (BI's supports managers decide too).
    # Turn it on in another area to designate reviewers there.
    Module(
        "aprobacion-apoyos-internos",
        "Aprobación de apoyos internos",
        ("bi",),
        "Aprueba o rechaza los apoyos internos pedidos desde la cotización",
    ),
    Module(
        "mapa-comercial",
        "Mapa comercial",
        ("comercial",),
        "Prospectos y clientes por zona, y rutas de visita",
    ),
    # Costos (Abastecimiento): the former «Control de Precios JDH», one key per view so a buyer
    # can hold only the novelties and an analyst all four (2026-11-23).
    Module(
        "analisis-entradas",
        "Análisis de entradas",
        ("abastecimiento",),
        "Entradas de compra contra la cotización vigente del proveedor",
    ),
    Module(
        "novedades-compras",
        "Novedades y notas crédito",
        ("abastecimiento",),
        "Novedades de las entradas de compra, su motivo y la nota crédito del proveedor",
    ),
    Module(
        "alzas-proveedor",
        "Alzas de proveedor",
        ("abastecimiento",),
        "Plantilla, carga y revisión de las alzas que envían los proveedores",
    ),
    Module(
        "acumulado-alzas",
        "Acumulado de alzas",
        ("abastecimiento",),
        "Histórico y análisis de las alzas de costo de los productos",
    ),
    # The criteria of Abastecimiento the area adjusts without a deploy (2026-12-09): today the
    # difference an entry may have against its quotation and still be correct (±1 %). Shown as
    # «Ajuste de criterios», like BI's (``ajuste-costos``): both will hold more rules.
    Module(
        "configuracion-costos",
        "Ajuste de criterios",
        ("abastecimiento",),
        "Criterios de Abastecimiento: umbral de novedad de las entradas de compra (±1 %)",
    ),
    # Permissions without a screen of their own (2026-12-04): what the products master of
    # Maestros shows beyond the catalog. Having the master (``maestros`` with ``productos``)
    # gives only the catalog; each of these opens one view or the margins, granted role by
    # role. In Comercial, Directors and Coordinators have the margins and advisors do not.
    Module(
        "productos-margenes",
        "Productos: márgenes",
        ("bi", "abastecimiento", "comercial"),
        "Márgenes e impuesto al licor en el maestro de productos",
    ),
    # The three views with the increase costs (2026-12-15): BI and Abastecimiento only.
    # Comercial is excluded, so neither a stored row nor the panel switches them on there; its
    # directors and coordinators see «Cambios de precio» (``productos-cambios-precio``) instead.
    Module(
        "productos-alzas",
        "Productos: histórico de alzas",
        ("bi", "abastecimiento"),
        "Histórico de alzas, con sus costos, en el maestro de productos",
        excluded_areas=("comercial",),
    ),
    Module(
        "productos-analisis-alzas",
        "Productos: análisis de alzas",
        ("bi", "abastecimiento"),
        "Análisis de las alzas por referencia en el maestro de productos",
        excluded_areas=("comercial",),
    ),
    Module(
        "productos-lotes-alzas",
        "Productos: lotes de cargue",
        ("bi", "abastecimiento"),
        "Lotes que llevan las alzas a SIESA, en el maestro de productos",
        excluded_areas=("comercial",),
    ),
    # Cambios de precio (2026-12-15): the same increases without a single cost, only the % of
    # variation, its status and the suggested optimal prices per channel. Read only. Since
    # 2026-12-18 every member of Comercial sees it, advisors included.
    Module(
        "productos-cambios-precio",
        "Productos: cambios de precio",
        ("comercial",),
        "Cambios de precio de los productos sin costos: variación y precios óptimos sugeridos",
        member_read=True,
    ),
    # Nivel de servicio (Abastecimiento, 2026-11-26): the fulfilled sales orders, out of the
    # area's Power BI board. ``pendientes-pedidos: manage`` gives reasons to the pending lines,
    # keeps the reasons' catalog and recalculates the ABCD; the dashboard only reads.
    Module(
        "pendientes-pedidos",
        "Pendientes de pedidos",
        ("abastecimiento",),
        "Líneas de pedidos cumplidos con pendiente, su motivo y su responsable",
    ),
    Module(
        "nivel-servicio",
        "Nivel de servicio",
        ("abastecimiento",),
        "Nivel de servicio por pedido, línea, cantidad y valor, por C.O. y responsable",
    ),
    # Nivel de servicio de proveedores (Abastecimiento, 2026-12-03): the fulfilled purchase
    # orders delivered on time, out of the area's own application. ``nivel-servicio-proveedores:
    # manage`` gives both reasons, writes observations, corrects the original order and keeps
    # the reasons and the delivery times; the novelties' ``manage`` gives the reason of the
    # delay to whole orders.
    Module(
        "nivel-servicio-proveedores",
        "Nivel de servicio proveedores",
        ("abastecimiento",),
        "Líneas de órdenes de compra cumplidas: entrega a tiempo, faltantes y sus motivos",
    ),
    Module(
        "novedades-entrega-proveedores",
        "Novedades de entrega",
        ("abastecimiento",),
        "Órdenes de compra entregadas fuera de tiempo y su motivo, por orden",
    ),
    # Its dashboard (2026-12-04): OTIF, value, lines, ABCD of suppliers and references, reasons
    # and C.O.; read only.
    Module(
        "tablero-proveedores",
        "Tablero de proveedores",
        ("abastecimiento",),
        "OTIF, cantidades, valor y líneas por proveedor, referencia, clase ABCD, motivo y C.O.",
    ),
    # Ventas e inventarios (2026-12-07): its own section, not a general master. Inventarios
    # reads today's stock against the cost of the sales live from the DWH; read only.
    Module(
        "inventarios",
        "Inventarios",
        ("bi", "abastecimiento"),
        "Inventario por C.O. y bodega contra la venta a costo: días, agotados y sobreinventario",
    ),
    # The purchases of the same section (2026-12-07), read live from the DWH; read only.
    Module(
        "odc-pendientes",
        "ODC pendientes",
        ("bi", "abastecimiento"),
        "Órdenes de compra por llegar: antigüedad, proveedor, C.O. y lead time pactado y real",
    ),
    Module(
        "compras-ingresadas",
        "Compras ingresadas",
        ("bi", "abastecimiento"),
        "Entradas de almacén menos devoluciones a proveedor por mes, proveedor, C.O. y grupo",
    ),
    # Its sales and gross margin (2026-12-07), from the daily copy; read only. The logistics
    # expense and the margin after it come later.
    Module(
        "ventas-margenes",
        "Ventas y márgenes",
        ("bi", "abastecimiento"),
        "Venta, venta a costo y margen bruto por día, mes o año, por C.O., bodega, grupo y canal",
    ),
    # Resumen 360 (2026-12-24): stock, days, committed and net capital, payables, sales, pending
    # orders and purchases on one page, below the area's overview; read only.
    Module(
        "resumen-360",
        "Resumen 360",
        ("bi", "abastecimiento"),
        "Inventario, días, capital, cuentas por pagar, ventas, ODC y compras en una página",
    ),
    # The month's settlement of the supplier supports (2026-11-24): BI only. ``read`` sees and
    # downloads it, ``manage`` recalculates and closes; the area's leader reopens.
    Module(
        "liquidacion-apoyos",
        "Liquidación de apoyos",
        ("bi",),
        "Cuánto reconoce cada proveedor por las ventas apoyadas del mes y el margen recompuesto",
        locked=True,
    ),
    # The cost rules of the quoter in one place (2026-11-25): the cost factor of each list
    # family, the negotiation threshold and the supplier branch per operation center. BI by
    # default; ``read`` sees them, ``manage`` changes them. Named «Ajuste de criterios» since
    # 2026-12-09 (it will hold more rules); the key stays, so no permission is lost.
    Module(
        "ajuste-costos",
        "Ajuste de criterios",
        ("bi",),
        "Criterios de BI: factor de costo por familia, umbral de negociación y sucursal del "
        "proveedor por C.O.",
    ),
    # Ajuste de márgenes (2026-12-17): each product's margins come from its supplier's margin
    # by channel, corrected by exceptions by SKU, group, subcategory or category. BI by
    # default; ``read`` sees them, ``manage`` changes them and every change recomputes.
    Module(
        "ajuste-margenes",
        "Ajuste de márgenes",
        ("bi",),
        "Margen por proveedor y canal, y excepciones por referencia, grupo, subcategoría o "
        "categoría",
    ),
    # Reglas de negocio (2026-12-15): what each rule of BI's modules does, where it applies and
    # how it is calculated, read from docs/reglas. ``read`` only: the documents change with the
    # code, in the same pull request.
    Module(
        "reglas-negocio",
        "Reglas de negocio",
        ("bi",),
        "Qué hace, dónde aplica y cómo se calcula cada regla de los módulos de BI",
    ),
    Module(
        MASTERS_MODULE,
        "Maestros",
        ("bi",),
        "Proveedores comerciales y legales, clientes y productos",
        configurable=True,
    ),
    # Its own panel in Maestros generales (2026-12-07): refreshes a DWH master (Clientes,
    # Productos) on demand. ``read`` sees the panel, ``manage`` launches a refresh.
    Module(
        "actualizacion-maestros",
        "Actualización de maestros",
        ("bi",),
        "Actualiza a pedido los maestros de clientes y productos del DWH y avisa al terminar",
    ),
)
_BY_KEY = {module.key: module for module in MODULES}


def get_module(key: str) -> Module | None:
    """The module with this key."""

    return _BY_KEY.get(key)


def is_enabled(area_slug: str, module_key: str, overrides: ModuleOverrides | None = None) -> bool:
    """Whether the module is switched on in the area.

    Args:
        area_slug (str): Area slug.
        module_key (str): Module key.
        overrides (ModuleOverrides | None): Stored choices; the default otherwise.

    Returns:
        bool: ``True`` when it is on.
    """

    module = _BY_KEY.get(module_key)
    if module is None or not module.allowed_in(area_slug):
        return False
    choice = (overrides or {}).get(area_slug, {}).get(module_key)
    return choice.is_enabled if choice is not None else module.in_area(area_slug)


def module_config(
    area_slug: str, module_key: str, overrides: ModuleOverrides | None = None
) -> Mapping[str, Any]:
    """The settings of a module in an area (empty when none were stored)."""

    choice = (overrides or {}).get(area_slug, {}).get(module_key)
    return choice.config if choice is not None else {}


def modules_for(area_slug: str, overrides: ModuleOverrides | None = None) -> list[Module]:
    """Modules switched on in an area.

    Args:
        area_slug (str): Area slug.
        overrides (ModuleOverrides | None): Stored choices; the catalog defaults otherwise.

    Returns:
        list[Module]: The modules, in catalog order.
    """

    return [module for module in MODULES if is_enabled(area_slug, module.key, overrides)]


def area_masters(area_slug: str, overrides: ModuleOverrides | None = None) -> tuple[str, ...]:
    """The general masters an area's ``maestros`` lists, in menu order; none when it is off.

    Settings without a list open every general master. A stored slug that is no longer in
    :data:`GENERAL_MASTERS` gives nothing.
    """

    if not is_enabled(area_slug, MASTERS_MODULE, overrides):
        return ()
    chosen = module_config(area_slug, MASTERS_MODULE, overrides).get("masters")
    if chosen is None:
        return GENERAL_MASTER_SLUGS
    return tuple(slug for slug in GENERAL_MASTER_SLUGS if slug in chosen)


def clean_module_config(module_key: str, config: Mapping[str, Any] | None) -> dict[str, Any]:
    """Check the settings of a module in an area.

    ``maestros`` takes ``{"masters": [slug, ...]}`` among :data:`GENERAL_MASTERS`
    (``null`` or absent: every one); the other modules take none.

    Raises:
        InvalidInputError: When the module is unknown or the settings do not fit it.
    """

    module = _BY_KEY.get(module_key)
    if module is None:
        raise InvalidInputError(f"El módulo {module_key} no existe")
    config = dict(config or {})
    if not module.configurable:
        if config:
            raise InvalidInputError(f"El módulo {module_key} no tiene configuración")
        return {}
    unknown = sorted(set(config) - {"masters"})
    if unknown:
        raise InvalidInputError(f"Configuración desconocida: {', '.join(unknown)}")
    masters = config.get("masters")
    if masters is None:
        return {}
    if not isinstance(masters, list) or not all(isinstance(slug, str) for slug in masters):
        raise InvalidInputError("masters debe ser una lista de identificadores de maestro")
    cleaned = {slug.strip().lower() for slug in masters if slug.strip()}
    unknown = sorted(cleaned - set(GENERAL_MASTER_SLUGS))
    if unknown:
        valid = ", ".join(GENERAL_MASTER_SLUGS)
        raise InvalidInputError(f"Maestro desconocido: {', '.join(unknown)} (válidos: {valid})")
    return {"masters": [slug for slug in GENERAL_MASTER_SLUGS if slug in cleaned]}


def implies(granted: str | None, wanted: str) -> bool:
    """Whether a granted action covers the wanted one (``manage`` covers ``read``).

    Args:
        granted (str | None): Action held, or ``None``.
        wanted (str): Action needed.

    Returns:
        bool: ``True`` when it is covered.
    """

    if granted is None:
        return False
    return granted == MANAGE or granted == wanted


def validate_grant(
    area_slug: str, module_key: str, action: str, overrides: ModuleOverrides | None = None
) -> tuple[str, str]:
    """Check a grant against the modules switched on in the area.

    Args:
        area_slug (str): Area the role belongs to.
        module_key (str): Module key, or ``*``.
        action (str): ``read`` or ``manage``.
        overrides (ModuleOverrides | None): Stored module choices.

    Returns:
        tuple[str, str]: The normalized module and action.

    Raises:
        InvalidInputError: When the action or the module is not valid for the area.
    """

    module_key = module_key.strip().lower()
    action = action.strip().lower()
    if action not in ACTIONS:
        raise InvalidInputError(f"La acción debe ser {READ} o {MANAGE}")
    if module_key == WILDCARD:
        return module_key, action
    if not is_enabled(area_slug, module_key, overrides):
        raise InvalidInputError(f"El módulo {module_key} no está activo en el área {area_slug}")
    return module_key, action
