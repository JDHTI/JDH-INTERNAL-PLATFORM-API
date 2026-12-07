"""The suppliers' agreed delivery days, from the table Nivel de servicio de proveedores keeps.

``supplier_sl_lead_times`` (migration 0107): one row per operation center and NIT, loaded from the
area's workbook. Read with plain SQL so this module does not depend on the other's models.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import text

from app.infrastructure.database import Database

_QUERY = text("select co, nit, days from supplier_sl_lead_times where days is not null")


class SqlAgreedLeadTimes:
    """Days by (operation center, NIT)."""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def agreed(self) -> Mapping[tuple[str, str], int]:
        async with self.database.session_factory() as session:
            rows = (await session.execute(_QUERY)).all()
        return {(str(co), str(nit)): int(days) for co, nit, days in rows}
