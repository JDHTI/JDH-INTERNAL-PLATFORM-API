"""The values a support's scope may take, read from the masters (2026-12-10).

The creation form offered only the regionals, business units and channels some support
already used, so a value nobody had used yet could not be picked. A support is matched against
the customer's branch (``order_validation.rules.scope_of``): its C.O. of billing
(``billing_center``) is the regional, plus its business unit and channel. Those are the
options, from the active customers. The warehouses come from ``sales_warehouses`` (the DWH's
``consumo.bodegas``, refreshed by the sales sync); a support's warehouse is its code.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from app.infrastructure.database import Database
from app.modules.commercial_masters.infrastructure.models import CustomerModel
from app.modules.sales.infrastructure.models import SalesWarehouseModel

C = CustomerModel
# Scope field of a support -> the customer master's column it is matched against.
_COLUMNS = {
    "regionals": C.billing_center,
    "business_units": C.business_unit,
    "channels": C.channel,
}


class SqlAlchemyScopeOptions:
    """Regionals, business units and channels of the active customers, and the warehouses."""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def scope_options(self) -> dict[str, Any]:
        """``{regionals, business_units, channels}`` (upper-case names, as a support stores
        them) and ``warehouses`` (``{code, name, co}``, by code)."""

        result: dict[str, Any] = {}
        async with self.database.session_factory() as session:
            for name, column in _COLUMNS.items():
                value = func.upper(func.trim(column))
                rows = await session.execute(
                    select(value).where(C.is_active.is_(True), func.trim(column) != "").distinct()
                )
                result[name] = sorted(item for (item,) in rows.all() if item)
            warehouses = await session.execute(
                select(
                    SalesWarehouseModel.code, SalesWarehouseModel.name, SalesWarehouseModel.co
                ).order_by(SalesWarehouseModel.code)
            )
            result["warehouses"] = [
                {"code": code, "name": name, "co": co} for code, name, co in warehouses.all()
            ]
        return result


__all__ = ["SqlAlchemyScopeOptions"]
