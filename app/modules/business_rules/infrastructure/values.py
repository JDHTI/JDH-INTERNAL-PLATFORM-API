"""The values of Ajuste de criterios, read from its service and repository."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from app.modules.business_rules.domain.values import RuleValues
from app.modules.cost_settings.domain.entities import CostSettings, SettlementSupplier

logger = logging.getLogger(__name__)


class _Settings(Protocol):
    async def current(self) -> CostSettings: ...


class _Suppliers(Protocol):
    async def settlement_suppliers(self) -> list[SettlementSupplier]: ...


class CostSettingsValues:
    """The parameters, the settlement suppliers and the branch rules in force."""

    def __init__(
        self,
        service: _Settings,
        repository: _Suppliers,
        defaults: Mapping[str, Decimal] | None = None,
    ) -> None:
        """Create the source.

        Args:
            service (_Settings): Ajuste de criterios' service (``current``).
            repository (_Suppliers): Its repository, for the suppliers' names.
            defaults (Mapping[str, Decimal] | None): The parameters' defaults, shown when the
                values cannot be read; the service's own (``defaults``) when not given.
        """

        self.service = service
        self.repository = repository
        self.defaults = dict(defaults if defaults is not None else service.defaults)  # type: ignore[attr-defined]

    async def values(self) -> RuleValues:
        """The values in force; the defaults (``live`` false) when the database fails.

        Returns:
            RuleValues: What the documents' markers show.
        """

        try:
            settings = await self.service.current()
            suppliers = await self.repository.settlement_suppliers()
        except Exception as exc:  # noqa: BLE001 - the page still shows, with the defaults
            logger.warning("business rules: Ajuste de criterios not read: %s", exc)
            return RuleValues(self.defaults, (), (), live=False)
        return RuleValues(
            dict(settings.parameters),
            tuple((item.supplier_code, item.supplier_name) for item in suppliers),
            tuple(rule for rule in settings.rules if rule.is_active),
            live=True,
        )
