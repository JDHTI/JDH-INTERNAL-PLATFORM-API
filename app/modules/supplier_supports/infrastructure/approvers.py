"""Who a margin request may be assigned to: the commercial master in the data warehouse.

``consumo.supervisores`` is the commercial master kept by hand: coordinators, directors and
people who are both (``rol``). A person's code is their ``nit``; ``correo`` their corporate
e-mail. A customer's suggested approver is the coordinator of the team of their salesperson
(``clientes.cod_vendedor`` → ``vendedores.equipo`` → ``equipos`` → ``supervisores``), the same
link the sales scope uses (``salespeople/infrastructure/dwh_roster.py``).
"""

from __future__ import annotations

import logging
import re

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.salespeople.infrastructure.dwh_roster import supervisor_teams_view
from app.modules.supplier_supports.domain.internal_requests import Approver

logger = logging.getLogger(__name__)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COORDINATOR = "lower(btrim(s.\"rol\")) IN ('coordinador', 'coordinador y director')"


def _text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


class WarehouseApproverDirectory:
    """The coordinators and directors, read live (a few dozen rows)."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 30.0
    ) -> None:
        """Create the directory.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError("Invalid data provider schema")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout

    async def _fetch(self, query: str, *args: object):
        try:
            return await self.connection.fetch(query, *args, timeout=self.timeout)
        except DataProviderUnavailable as exc:
            logger.warning("approvers: warehouse query failed: %s", exc.__cause__ or exc)
            raise DependencyUnavailableError(
                "No se pudo consultar el maestro comercial; inténtalo de nuevo en unos minutos"
            ) from exc

    async def approvers(self) -> list[Approver]:
        """Every coordinator and director of the master with a code, by name."""

        s = f'"{self.schema}"'
        rows = await self._fetch(
            'SELECT btrim(s."nit") AS code, max(s."nombre") AS name,'
            ' lower(max(btrim(s."correo"))) AS email, max(btrim(s."rol")) AS role,'
            ' max(s."equipo") AS team'
            f" FROM {s}.\"supervisores\" s WHERE coalesce(btrim(s.\"nit\"), '') <> ''"
            " GROUP BY 1 ORDER BY 2, 1"
        )
        return [
            Approver(
                code=row["code"],
                name=_text(row["name"]),
                email=_text(row["email"]),
                role=_text(row["role"]),
                team=_text(row["team"]),
            )
            for row in rows
        ]

    async def suggested(self, customer_nit: str) -> str | None:
        """Who is in charge of the team of the customer's salesperson (the one of most of their
        active branches): the team's director in ``supervisor_equipos`` (dwh-platform PR #184),
        else its coordinator; without that view, the coordinator of ``supervisores``. ``None``
        without one."""

        s = f'"{self.schema}"'
        seller = (
            "WITH seller AS ("
            ' SELECT btrim(c."cod_vendedor") AS code, count(*) AS branches'
            f' FROM {s}."clientes" c'
            ' WHERE (btrim(c."nit") = $1 OR btrim(c."identificacion") = $1)'
            " AND coalesce(btrim(c.\"cod_vendedor\"), '') <> ''"
            " GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1)"
        )
        if await supervisor_teams_view(self.connection, self.schema, self.timeout):
            query = (
                f'{seller} SELECT btrim(l."nit") AS code FROM seller'
                f' JOIN {s}."vendedores" v ON btrim(v."codigo") = seller.code'
                f' JOIN {s}."supervisor_equipos" l ON l."equipo" = v."equipo"'
                " ORDER BY (l.\"rol\" = 'Director') DESC, 1 LIMIT 1"
            )
        else:
            query = (
                f'{seller} SELECT min(btrim(s."nit")) AS code FROM seller'
                f' JOIN {s}."vendedores" v ON btrim(v."codigo") = seller.code'
                f' JOIN {s}."equipos" e ON e."nombre" = v."equipo"'
                f' JOIN {s}."supervisores" s ON s."equipo_key" = e."equipo_key"'
                f" WHERE {_COORDINATOR}"
            )
        rows = await self._fetch(query, customer_nit.strip())
        return _text(rows[0]["code"]) if rows else None


__all__ = ["WarehouseApproverDirectory"]
