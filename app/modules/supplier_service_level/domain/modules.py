"""The two permission keys of Nivel de servicio de proveedores, one per view."""

from __future__ import annotations

# The lines of the fulfilled purchase orders: read sees them and their KPIs; manage gives both
# reasons, writes observations, corrects the original order and keeps the reasons and the
# suppliers' delivery times.
SUPPLIER_SERVICE_LEVEL = "nivel-servicio-proveedores"
# The late orders grouped by C.O. + supplier + order: manage gives one reason to all their late
# lines at once.
DELIVERY_NOVELTIES = "novedades-entrega-proveedores"
MODULE_KEYS = (SUPPLIER_SERVICE_LEVEL, DELIVERY_NOVELTIES)

__all__ = ["DELIVERY_NOVELTIES", "MODULE_KEYS", "SUPPLIER_SERVICE_LEVEL"]
