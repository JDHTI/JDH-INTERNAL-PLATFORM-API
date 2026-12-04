"""Who reads and who manages each view of Nivel de servicio de proveedores."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import ForbiddenError
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_service_level.domain.modules import (
    DELIVERY_NOVELTIES,
    SUPPLIER_DASHBOARD,
    SUPPLIER_SERVICE_LEVEL,
)
from app.modules.supplier_service_level.domain.ports import ModulePolicy


@dataclass(frozen=True)
class ModuleAccess:
    can_read: bool
    can_manage: bool


class _NoPolicy:
    """A key nobody holds (tests that do not care for the dashboard)."""

    async def is_manager(self, principal: Principal) -> bool:
        return False

    async def can_read(self, principal: Principal) -> bool:
        return False


class SupplierServiceLevelAccess:
    """The permission policy of each key of the module, asked by key."""

    def __init__(
        self,
        service_level: ModulePolicy,
        novelties: ModulePolicy,
        dashboard: ModulePolicy | None = None,
    ) -> None:
        """Create the access.

        Args:
            service_level (ModulePolicy): ``nivel-servicio-proveedores``.
            novelties (ModulePolicy): ``novedades-entrega-proveedores``.
            dashboard (ModulePolicy | None): ``tablero-proveedores`` (read only).
        """

        self.policies: dict[str, ModulePolicy] = {
            SUPPLIER_SERVICE_LEVEL: service_level,
            DELIVERY_NOVELTIES: novelties,
            SUPPLIER_DASHBOARD: dashboard or _NoPolicy(),
        }

    async def permissions(self, principal: Principal) -> dict[str, ModuleAccess]:
        access: dict[str, ModuleAccess] = {}
        for key, policy in self.policies.items():
            manage = await policy.is_manager(principal)
            access[key] = ModuleAccess(
                can_read=manage or await policy.can_read(principal), can_manage=manage
            )
        return access

    async def require_manage(
        self, principal: Principal, keys: tuple[str, ...], message: str
    ) -> None:
        """Raise unless the caller manages one of the keys.

        Raises:
            ForbiddenError: With ``message``.
        """

        for key in keys:
            if await self.policies[key].is_manager(principal):
                return
        raise ForbiddenError(message)


__all__ = ["ModuleAccess", "SupplierServiceLevelAccess"]
