"""What a product is for the platform beyond its SIESA row (2026-12-18).

SIESA files services (``SERVICIOS``) as items: they are not products, so the products master
and the quoter leave them out. A product sold by the unit has no packaging factor in SIESA:
its packaging unit is 1.
"""

from __future__ import annotations

from decimal import Decimal

SERVICE_CATEGORIES = frozenset({"SERVICIOS"})


def is_service(category: str | None) -> bool:
    """Whether the category is a service, not a product."""

    return (category or "").strip().upper() in SERVICE_CATEGORIES


def pack_units(pack_factor: Decimal | None, category: str | None) -> Decimal | None:
    """The packaging unit to show: the factor when it has one (above 0), else 1; a service
    has none."""

    if pack_factor is not None and pack_factor > 0:
        return pack_factor
    return None if is_service(category) else Decimal(1)


__all__ = ["SERVICE_CATEGORIES", "is_service", "pack_units"]
