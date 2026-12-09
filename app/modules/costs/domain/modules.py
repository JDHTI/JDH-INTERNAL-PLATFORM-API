"""The permission keys of Costos, one per view (catalog ``app/modules/areas``)."""

from __future__ import annotations

ENTRIES = "analisis-entradas"
NOVELTIES = "novedades-compras"
INCREASES = "alzas-proveedor"
LEDGER = "acumulado-alzas"
# The thresholds of Costos (2026-12-09).
SETTINGS = "configuracion-costos"
MODULE_KEYS = (ENTRIES, NOVELTIES, INCREASES, LEDGER, SETTINGS)

__all__ = ["ENTRIES", "INCREASES", "LEDGER", "MODULE_KEYS", "NOVELTIES", "SETTINGS"]
