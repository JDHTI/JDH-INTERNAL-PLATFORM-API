"""What the Reglas de negocio module needs from outside."""

from __future__ import annotations

from typing import Protocol

from app.modules.business_rules.domain.document import RuleDocument
from app.modules.business_rules.domain.values import RuleValues


class RuleDocuments(Protocol):
    """The rule documents of the deploy."""

    async def documents(self) -> list[RuleDocument]:
        """Every rule document, parsed.

        Returns:
            list[RuleDocument]: The documents, in no particular order.
        """
        ...


class RuleValuesSource(Protocol):
    """The values of Ajuste de criterios the documents show."""

    async def values(self) -> RuleValues:
        """The values in force, or the defaults when they cannot be read.

        Returns:
            RuleValues: The values, with ``live`` false when they are the defaults.
        """
        ...
