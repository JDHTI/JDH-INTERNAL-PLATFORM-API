"""Types of notice the platform's modules raise, declared in code.

A module calls ``NotificationService.notify(type_key, ...)``; the type says what the notice
is, which areas get it when TI has not configured it (``default_area_slugs``) and which
pages it opens (``links``). TI chooses the areas in its panel (``notification_routes``);
adding a type needs no migration.

Who in an area receives it: the active people who may read the module of one of its
links there (the responsible and the leader always, the rest by their role), and each one
opens the first link they can read. A type without links reaches the whole area.

A notice about one person's own request (``notify(only=...)``) reaches just them: the
areas only say which page each one opens, and turning the type off silences it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from string import Formatter
from typing import Any

from app.core.errors import InvalidInputError


@dataclass(frozen=True)
class Link:
    """A page a notice opens, guarded by a module of the areas catalog.

    ``path`` is a UI path; ``{area}`` is the slug of the area the person received it
    through, and the other fields come from the ``params`` of ``notify``.
    """

    module: str
    path: str


@dataclass(frozen=True)
class NotificationType:
    """One kind of notice a module raises."""

    key: str
    label: str
    description: str
    # The module that raises it (shown in TI's panel).
    origin: str
    default_area_slugs: tuple[str, ...] = ()
    links: tuple[Link, ...] = ()

    @property
    def modules(self) -> tuple[str, ...]:
        """The modules whose readers receive it, in the order the links prefer them."""

        return tuple(dict.fromkeys(link.module for link in self.links))


TYPES: tuple[NotificationType, ...] = (
    # Abastecimiento approves a supplier's increase (2026-12-11). Whoever reads the increases
    # of Abastecimiento (``acumulado-alzas``) opens the accumulated view; the rest, the
    # history of increases in the products master (``productos-alzas``; without
    # ``?vista=alzas`` that page opens the catalog). Since 2026-12-15 Comercial cannot hold
    # ``productos-alzas``: its members receive it through «Cambios de precio»
    # (``productos-cambios-precio``, without costs), which every member of Comercial reads
    # since 2026-12-18, advisors included.
    NotificationType(
        key="costos.alza-aprobada",
        label="Alza de proveedor aprobada",
        description="Abastecimiento aprobó el alza de costo de uno o más productos.",
        origin="alzas-proveedor",
        default_area_slugs=("comercial",),
        links=(
            Link("acumulado-alzas", "/{area}/acumulado-alzas"),
            Link("productos-alzas", "/{area}/maestros/productos?vista=alzas"),
            Link("productos-cambios-precio", "/{area}/maestros/productos?vista=cambios"),
        ),
    ),
    # A customer quotation goes to validation to create or update a price list (2026-12-18):
    # BI validates it from Actualización de listas › Cotizaciones.
    NotificationType(
        key="cotizaciones.solicitud-lista",
        label="Cotización por validar",
        description=(
            "Un comercial envió una cotización para crear o actualizar una lista de precios."
        ),
        origin="cotizador",
        default_area_slugs=("bi",),
        links=(
            Link(
                "actualizacion-listas", "/{area}/actualizacion-listas/cotizaciones/{quotation_id}"
            ),
            Link("cotizador", "/{area}/cotizador/{quotation_id}"),
        ),
    ),
    # A list update goes to validation (2026-12-18).
    NotificationType(
        key="listas.solicitud-actualizacion",
        label="Actualización de lista por validar",
        description="Se envió una actualización de lista de precios para validar.",
        origin="actualizacion-listas",
        default_area_slugs=("bi",),
        links=(Link("actualizacion-listas", "/{area}/actualizacion-listas/{quotation_id}"),),
    ),
    # BI loaded the prices in SIESA (2026-12-23): only whoever created the update or sent it
    # to validation hears it (``only``).
    NotificationType(
        key="listas.actualizacion-cargada",
        label="Actualización de lista cargada en SIESA",
        description="La lista ya se cargó en SIESA. Solo le llega a quien la creó o la envió.",
        origin="actualizacion-listas",
        default_area_slugs=("comercial", "bi"),
        links=(Link("actualizacion-listas", "/{area}/actualizacion-listas/{quotation_id}"),),
    ),
    NotificationType(
        key="cotizaciones.lista-cargada",
        label="Lista de una cotización cargada en SIESA",
        description=(
            "La lista que pidió una cotización ya se cargó en SIESA. Solo le llega a quien la "
            "creó o la envió."
        ),
        origin="cotizador",
        default_area_slugs=("comercial", "bi"),
        links=(
            Link("cotizador", "/{area}/cotizador/{quotation_id}"),
            Link(
                "actualizacion-listas", "/{area}/actualizacion-listas/cotizaciones/{quotation_id}"
            ),
        ),
    ),
)
_BY_KEY = {item.key: item for item in TYPES}


def get_type(key: str) -> NotificationType | None:
    """The type with this key."""

    return _BY_KEY.get(key)


def require_type(key: str) -> NotificationType:
    """The type with this key.

    Raises:
        InvalidInputError: When no type has it.
    """

    found = _BY_KEY.get(key)
    if found is None:
        raise InvalidInputError(f"El tipo de notificación {key} no existe")
    return found


def path_for(
    kind: NotificationType, module: str | None, area_slug: str, params: Mapping[str, Any]
) -> str:
    """The page a person opens: the link of their module, or the area's home without links.

    Args:
        kind (NotificationType): The type.
        module (str | None): The module the person reads (``None`` without links).
        area_slug (str): The area the person received it through.
        params (Mapping[str, Any]): Values for the path.

    Returns:
        str: A UI path.

    Raises:
        InvalidInputError: When the path needs a value that ``params`` lacks.
    """

    link = next((link for link in kind.links if link.module == module), None)
    if link is None:
        return f"/{area_slug}"
    values = {"area": area_slug, **params}
    missing = [
        name for _, name, _, _ in Formatter().parse(link.path) if name and name not in values
    ]
    if missing:
        raise InvalidInputError(f"Falta {', '.join(missing)} para el enlace de {kind.key}")
    return link.path.format_map(values)
