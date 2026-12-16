"""The sales team of each salesperson, from the reps master (``consumo.vendedores``).

The retained orders file names the salesperson (the order header's «Nombre vendedor cliente")
as the reps master does (``AGUILAR URIBE CAROLINA``), so the team is found by name
(2026-12-16: the 40 salespeople of the latest file all matched). A name held by two reps takes
the active one's team.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.order_validation.domain.rules import seller_key

logger = logging.getLogger(__name__)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The master changes with its monthly load: ten minutes is fresh enough for a filter.
_TTL_SECONDS = 600.0


class WarehouseSellerTeams:
    """The team of each salesperson of a file, read from the reps master."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 15.0
    ) -> None:
        """Create the source.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError("Invalid data provider schema")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout
        self._master: dict[str, str] | None = None
        self._read_at = 0.0

    async def _all(self) -> dict[str, str]:
        if self._master is not None and time.monotonic() - self._read_at < _TTL_SECONDS:
            return self._master
        try:
            rows = await self.connection.fetch(
                'SELECT "nombre", "equipo", "estado"'
                f' FROM "{self.schema}"."vendedores"'
                " WHERE coalesce(btrim(\"equipo\"), '') <> ''"
                ' ORDER BY ("estado" = \'A\') DESC, "codigo"',
                timeout=self.timeout,
            )
        except DataProviderUnavailable as exc:
            logger.warning("order validation: reps master not read: %r", exc.__cause__ or exc)
            raise DependencyUnavailableError(
                "No se pudo leer el maestro de vendedores del datawarehouse; inténtalo de nuevo "
                "en unos minutos"
            ) from exc
        master: dict[str, str] = {}
        for row in rows:
            key = seller_key(row["nombre"])
            # Active reps come first: a name held twice keeps the active one's team.
            if key and key not in master:
                master[key] = " ".join(str(row["equipo"]).split())
        self._master, self._read_at = master, time.monotonic()
        return master

    async def teams(self, names: Sequence[str]) -> dict[str, str]:
        """The team of each salesperson, keyed by :func:`seller_key`; unknown names are left out.

        Raises:
            DependencyUnavailableError: The warehouse could not be read.
        """

        wanted = {key for name in names if (key := seller_key(name))}
        if not wanted:
            return {}
        master = await self._all()
        return {key: master[key] for key in wanted if key in master}


__all__ = ["WarehouseSellerTeams"]
