"""The regional and warehouse filter of «Cambios de precio» (2026-12-21), the quoter's.

The operation centers come with their regional (``consumo.centros_operacion``) and the
warehouse groups SIESA classifies for the platform: main (``BP``), spot requests (``BSP``) and
promotional (``PROMO``). A choice is one or more centers and, inside each, some of its groups:
a center with no group ticked counts every active warehouse it has.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# The groups in the order the filter lists them.
SITE_CLASSES: tuple[str, ...] = ("BP", "BSP", "PROMO")
SITE_CLASS_LABELS: dict[str, str] = {
    "BP": "Bodegas principales",
    "BSP": "Bodegas solicitudes puntuales",
    "PROMO": "Bodegas promocionales",
}
# More centers than the master has would be a malformed link, not a filter.
MAX_SITE_CENTERS = 30


@dataclass(frozen=True)
class SiteWarehouse:
    """A warehouse of a group (``BP``, ``BSP`` or ``PROMO``) inside its operation center."""

    code: str
    name: str | None
    classification: str


@dataclass(frozen=True)
class SiteCenter:
    """An active operation center, its regional and its classified warehouses."""

    code: str
    name: str | None
    regional_code: str | None = None
    regional_name: str | None = None
    warehouses: tuple[SiteWarehouse, ...] = ()


@dataclass(frozen=True)
class SiteChoice:
    """What a choice reads in the inventory: the centers taken whole (every active warehouse)
    and the warehouses of the groups ticked inside the others."""

    centers: tuple[str, ...]
    whole_centers: tuple[str, ...]
    warehouses: tuple[str, ...]


def parse_group(value: str) -> tuple[str, str]:
    """``"001:BP"`` as ``("001", "BP")``.

    Raises:
        ValueError: Not a center and a known group.
    """

    center, separator, classification = value.strip().partition(":")
    center, classification = center.strip(), classification.strip().upper()
    if not separator or not center or classification not in SITE_CLASSES:
        raise ValueError(f"Grupo de bodegas inválido: «{value.strip()}»; usa C.O.:BP, BSP o PROMO")
    return center, classification


def site_choice(
    sites: Sequence[SiteCenter], centers: Sequence[str], groups: Sequence[str]
) -> SiteChoice | None:
    """The choice of ``centers`` and ``groups`` (``"001:BP"``); ``None`` without a center.

    Raises:
        ValueError: A group without its center, an unknown center or group, a group the center
            does not have, or more than :data:`MAX_SITE_CENTERS` centers. The message is the
            one to show.
    """

    chosen = tuple(dict.fromkeys(code.strip() for code in centers if code and code.strip()))
    ticked = [parse_group(value) for value in groups if value and value.strip()]
    if not chosen:
        if ticked:
            raise ValueError("Elige el C.O. de las bodegas")
        return None
    if len(chosen) > MAX_SITE_CENTERS:
        raise ValueError(f"Se filtra por hasta {MAX_SITE_CENTERS} C.O. a la vez")
    by_code = {center.code: center for center in sites}
    unknown = [code for code in chosen if code not in by_code]
    if unknown:
        raise ValueError(f"C.O. desconocido: {', '.join(unknown)}")
    warehouses: list[str] = []
    grouped: set[str] = set()
    for center_code, classification in dict.fromkeys(ticked):
        if center_code not in chosen:
            raise ValueError(f"Las bodegas del C.O. {center_code} van con su C.O. marcado")
        codes = [
            warehouse.code
            for warehouse in by_code[center_code].warehouses
            if warehouse.classification == classification
        ]
        if not codes:
            label = SITE_CLASS_LABELS[classification].lower()
            raise ValueError(f"El C.O. {center_code} no tiene {label}")
        grouped.add(center_code)
        warehouses.extend(codes)
    return SiteChoice(
        centers=chosen,
        whole_centers=tuple(code for code in chosen if code not in grouped),
        warehouses=tuple(dict.fromkeys(warehouses)),
    )


__all__ = [
    "MAX_SITE_CENTERS",
    "SITE_CLASSES",
    "SITE_CLASS_LABELS",
    "SiteCenter",
    "SiteChoice",
    "SiteWarehouse",
    "parse_group",
    "site_choice",
]
