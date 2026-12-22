"""The sales force from the data warehouse.

- Salespeople: ``consumo.vendedores``. ``codigo`` is the salesperson, ``correo`` the corporate
  e-mail (filled for a minority), ``equipo`` the name of their team.
- Coordinators: the commercial master ``consumo.supervisores`` (kept by hand), never SIESA's
  ``cod_supervisor`` (2026-11-24). A coordinator's code is their ``nit``, ``correo`` their
  e-mail, and ``equipo_key`` their team in ``consumo.equipos``.
- A coordinator's salespeople are the active ones whose ``vendedores.equipo`` is the name of
  their team (``vendedores`` does not publish ``equipo_key``; team names are unique).
- A coordinator may coordinate several teams (2026-12-16, dwh-platform PR #184): the view
  ``consumo.supervisor_equipos`` has a row per person, team and role (``Coordinador`` or
  ``Director`` in that team). While the warehouse does not have it, the roster reads the one
  team of ``supervisores`` as before (:func:`supervisor_teams_view`).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from typing import Any

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.salespeople.domain.entities import SELLER, SUPERVISOR, RosterEntry

logger = logging.getLogger(__name__)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# A row of the master that coordinates a team ("Director" alone has none).
_COORDINATOR = "lower(btrim(s.\"rol\")) IN ('coordinador', 'coordinador y director')"
# Whether the warehouse has the view, by connection and schema, for ten minutes.
_VIEW_TTL = 600.0
_views: dict[tuple[int, str], tuple[bool, float]] = {}


async def supervisor_teams_view(connection: Any, schema: str, timeout: float | None = None) -> bool:
    """Whether ``<schema>.supervisor_equipos`` exists (dwh-platform PR #184 deployed) and the
    platform's role may read it (a view without the grant would fail every read).

    Read once every ten minutes per connection; a failure answers ``False`` (the old reads).
    """

    key = (id(connection), schema)
    cached = _views.get(key)
    now = time.monotonic()
    if cached is not None and cached[1] > now:
        return cached[0]
    try:
        rows = await connection.fetch(
            "SELECT coalesce(has_table_privilege(to_regclass($1), 'SELECT'), false) AS found",
            f'"{schema}"."supervisor_equipos"',
            timeout=timeout,
        )
        found = bool(rows and _value(rows[0], "found"))
    except Exception:  # noqa: BLE001 - without the answer the old reads stay
        logger.warning("salespeople: could not check supervisor_equipos", exc_info=True)
        found = False
    _views[key] = (found, now + _VIEW_TTL)
    return found


def _value(row: Any, name: str) -> Any:
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None


def _text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


class WarehouseSalesRoster:
    """Salespeople and supervisors, read live (the view has a few hundred rows)."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 30.0
    ) -> None:
        """Create the roster.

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
        self.view = f'"{schema}"."vendedores"'
        self.coordinators = f'"{schema}"."supervisores"'
        self.teams = f'"{schema}"."equipos"'
        self.links = f'"{schema}"."supervisor_equipos"'
        self.timeout = timeout

    async def _several_teams(self) -> bool:
        return await supervisor_teams_view(self.connection, self.schema, self.timeout)

    async def _fetch(self, query: str, *args: object):
        try:
            return await self.connection.fetch(query, *args, timeout=self.timeout)
        except DataProviderUnavailable as exc:
            logger.warning("salespeople: warehouse query failed: %s", exc.__cause__ or exc)
            raise DependencyUnavailableError(
                "No se pudo consultar el datawarehouse; inténtalo de nuevo en unos minutos"
            ) from exc

    @staticmethod
    def _seller(row) -> RosterEntry:
        return RosterEntry(
            kind=SELLER,
            code=str(row["codigo"]).strip(),
            name=_text(row["nombre"]),
            email=(_text(row["correo"]) or "").lower() or None,
            supervisor_code=_text(row["coordinator"]),
            is_active=row["estado"] == "A",
            team=_text(row["equipo"]),
            regional=_text(_value(row, "regional")),
        )

    def _sellers_query(self, where: str = "", several: bool = False) -> str:
        """Salespeople with their team and the coordinator of that team in the commercial
        master (the lowest code if a team ever had two). With ``several`` the coordinator comes
        from ``supervisor_equipos`` (a person may coordinate several teams)."""

        if several:
            coordinator = (
                f' (SELECT min(btrim(l."nit")) FROM {self.links} l'
                ' WHERE l."equipo" = v."equipo" AND l."rol" = \'Coordinador\') AS coordinator'
            )
        else:
            coordinator = (
                f' (SELECT min(btrim(s."nit")) FROM {self.coordinators} s'
                f' JOIN {self.teams} e ON e."equipo_key" = s."equipo_key"'
                f' WHERE e."nombre" = v."equipo" AND {_COORDINATOR}) AS coordinator'
            )
        return (
            f'SELECT v."codigo", v."nombre", v."correo", v."estado", v."equipo",'
            f' v."regional",{coordinator}'
            f' FROM {self.view} v {where} ORDER BY v."codigo"'
        )

    async def sellers(self) -> list[RosterEntry]:
        """Every salesperson, active or not, by code."""

        query = self._sellers_query(several=await self._several_teams())
        return [self._seller(row) for row in await self._fetch(query)]

    async def supervisors(self) -> list[RosterEntry]:
        """The coordinators of the commercial master, by code (``nit``), with their e-mail and
        team (their teams, comma-separated, when they coordinate several). One without a team
        is listed inactive: it gives no salespeople."""

        if await self._several_teams():
            team = (
                'string_agg(DISTINCT l."equipo", \', \' ORDER BY l."equipo") AS team'
                f" FROM {self.coordinators} s"
                f' LEFT JOIN {self.links} l ON l."supervisor_key" = s."supervisor_key"'
                " AND l.\"rol\" = 'Coordinador'"
            )
        else:
            team = (
                f'max(e."nombre") AS team FROM {self.coordinators} s'
                f' LEFT JOIN {self.teams} e ON e."equipo_key" = s."equipo_key"'
            )
        rows = await self._fetch(
            f'SELECT btrim(s."nit") AS code, max(s."nombre") AS name,'
            f' lower(max(btrim(s."correo"))) AS email, {team}'
            f" WHERE coalesce(btrim(s.\"nit\"), '') <> '' AND {_COORDINATOR}"
            " GROUP BY 1 ORDER BY 1"
        )
        return [
            RosterEntry(
                SUPERVISOR,
                row["code"],
                _text(row["name"]),
                email=_text(row["email"]),
                team=_text(row["team"]),
                is_active=row["team"] is not None,
            )
            for row in rows
        ]

    async def directors(self) -> list[RosterEntry]:
        """The directors of the commercial master (``rol`` Director, or Coordinador y
        Director), by code (``nit``), for the commercial view (2026-12-18)."""

        rows = await self._fetch(
            f'SELECT btrim(s."nit") AS code, max(s."nombre") AS name,'
            f' lower(max(btrim(s."correo"))) AS email FROM {self.coordinators} s'
            " WHERE coalesce(btrim(s.\"nit\"), '') <> ''"
            " AND lower(btrim(s.\"rol\")) IN ('director', 'coordinador y director')"
            " GROUP BY 1 ORDER BY 2"
        )
        return [
            RosterEntry(SUPERVISOR, row["code"], _text(row["name"]), email=_text(row["email"]))
            for row in rows
        ]

    async def supervisors_by_email(self, email: str) -> list[str]:
        """Codes of the coordinators of the commercial master with this e-mail."""

        rows = await self._fetch(
            f'SELECT DISTINCT btrim(s."nit") AS code FROM {self.coordinators} s'
            ' WHERE lower(btrim(s."correo")) = $1'
            f" AND coalesce(btrim(s.\"nit\"), '') <> '' AND {_COORDINATOR} ORDER BY 1",
            email.strip().lower(),
        )
        return [row["code"] for row in rows]

    async def sellers_by_email(self, email: str) -> list[RosterEntry]:
        """Active salespeople with this e-mail (stored upper case in SIESA)."""

        rows = await self._fetch(
            self._sellers_query(
                'WHERE lower(v."correo") = $1 AND v."estado" = \'A\'',
                several=await self._several_teams(),
            ),
            email.strip().lower(),
        )
        return [self._seller(row) for row in rows]

    async def team(self, supervisor_codes: Sequence[str]) -> list[str]:
        """Codes of the active salespeople in the teams of these coordinators: every team they
        coordinate in ``supervisor_equipos``; without it, the master's one ``equipo_key`` ->
        ``equipos.nombre`` -> ``vendedores.equipo``."""

        if not supervisor_codes:
            return []
        if await self._several_teams():
            query = (
                f'SELECT DISTINCT btrim(v."codigo") AS code FROM {self.links} l'
                f' JOIN {self.view} v ON v."equipo" = l."equipo"'
                ' WHERE btrim(l."nit") = ANY($1::text[]) AND l."rol" = \'Coordinador\''
                " AND v.\"estado\" = 'A' ORDER BY 1"
            )
        else:
            query = (
                f'SELECT DISTINCT btrim(v."codigo") AS code FROM {self.coordinators} s'
                f' JOIN {self.teams} e ON e."equipo_key" = s."equipo_key"'
                f' JOIN {self.view} v ON v."equipo" = e."nombre"'
                f' WHERE btrim(s."nit") = ANY($1::text[]) AND {_COORDINATOR}'
                " AND v.\"estado\" = 'A' ORDER BY 1"
            )
        rows = await self._fetch(query, list(supervisor_codes))
        return [row["code"] for row in rows]
