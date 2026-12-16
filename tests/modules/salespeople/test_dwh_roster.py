"""The roster reads coordinators and teams from the commercial master, never from SIESA's
``cod_supervisor`` (2026-11-24); with ``supervisor_equipos`` a coordinator may hold several
teams (2026-12-16)."""

from __future__ import annotations

import pytest

from app.modules.salespeople.infrastructure import dwh_roster
from app.modules.salespeople.infrastructure.dwh_roster import WarehouseSalesRoster


class Connection:
    """Answers with fixed rows and keeps every query; ``view`` says whether the warehouse has
    ``supervisor_equipos``."""

    def __init__(self, rows, view: bool = False) -> None:
        self.rows = rows
        self.view = view
        self.queries: list[tuple[str, tuple]] = []

    async def fetch(self, query, *args, timeout=None):
        if "to_regclass" in query:
            return [{"found": self.view}]
        self.queries.append((query, args))
        return self.rows


@pytest.fixture(autouse=True)
def _fresh_view_cache():
    dwh_roster._views.clear()
    yield
    dwh_roster._views.clear()


async def test_a_coordinators_team_comes_from_the_master() -> None:
    connection = Connection([{"code": "0080"}, {"code": "0109"}])

    codes = await WarehouseSalesRoster(connection).team(["8104570"])

    query, args = connection.queries[-1]
    assert codes == ["0080", "0109"] and args == (["8104570"],)
    assert '"consumo"."supervisores"' in query and '"consumo"."equipos"' in query
    assert 'v."equipo" = e."nombre"' in query and "cod_supervisor" not in query
    assert "'coordinador y director'" in query


async def test_with_the_view_a_coordinator_takes_every_team_they_coordinate() -> None:
    connection = Connection([{"code": "0080"}], view=True)

    codes = await WarehouseSalesRoster(connection).team(["43483855"])

    query, args = connection.queries[-1]
    assert codes == ["0080"] and args == (["43483855"],)
    assert '"consumo"."supervisor_equipos"' in query and "l.\"rol\" = 'Coordinador'" in query
    assert '"consumo"."supervisores"' not in query


async def test_coordinators_are_listed_from_the_master_with_their_team() -> None:
    connection = Connection(
        [
            {
                "code": "8104570",
                "name": "ROJAS CHAVARRIA JUAN CARLOS",
                "email": "juan.rojas@jdh.com.co",
                "team": "SENIOR MEDELLIN",
            },
            {"code": "1", "name": "SIN EQUIPO", "email": None, "team": None},
        ]
    )

    found = await WarehouseSalesRoster(connection).supervisors()

    assert [(e.code, e.email, e.team, e.is_active) for e in found] == [
        ("8104570", "juan.rojas@jdh.com.co", "SENIOR MEDELLIN", True),
        ("1", None, None, False),
    ]
    assert "cod_supervisor" not in connection.queries[-1][0]


async def test_with_the_view_a_coordinator_lists_their_teams() -> None:
    connection = Connection(
        [
            {
                "code": "43483855",
                "name": "GIRALDO MAZO LADY YOHANA",
                "email": "coordinador.comercial@jdh.com.co",
                "team": "CALL CENTER MEDELLIN, JUNIOR MEDELLIN",
            }
        ],
        view=True,
    )

    (found,) = await WarehouseSalesRoster(connection).supervisors()

    assert found.team == "CALL CENTER MEDELLIN, JUNIOR MEDELLIN" and found.is_active
    assert "string_agg" in connection.queries[-1][0]


async def test_a_coordinator_is_found_by_the_masters_email() -> None:
    connection = Connection([{"code": "8104570"}])

    codes = await WarehouseSalesRoster(connection).supervisors_by_email(" Juan.Rojas@jdh.com.co ")

    query, args = connection.queries[-1]
    assert codes == ["8104570"] and args == ("juan.rojas@jdh.com.co",)
    assert 'lower(btrim(s."correo")) = $1' in query


@pytest.mark.parametrize("view", [False, True])
async def test_a_salespersons_coordinator_is_the_one_of_their_team(view) -> None:
    connection = Connection(
        [
            {
                "codigo": "0080 ",
                "nombre": "ARISMENDY",
                "correo": None,
                "estado": "A",
                "equipo": "SENIOR MEDELLIN",
                "coordinator": "8104570",
            }
        ],
        view=view,
    )

    (seller,) = await WarehouseSalesRoster(connection).sellers()

    assert (seller.code, seller.team, seller.supervisor_code) == (
        "0080",
        "SENIOR MEDELLIN",
        "8104570",
    )
    query = connection.queries[-1][0]
    assert "cod_supervisor" not in query
    assert ('"consumo"."supervisor_equipos"' in query) is view


async def test_the_view_check_is_cached_and_a_failure_keeps_the_old_reads() -> None:
    class Broken(Connection):
        async def fetch(self, query, *args, timeout=None):
            if "to_regclass" in query:
                raise RuntimeError("down")
            return await super().fetch(query, *args, timeout=timeout)

    assert await dwh_roster.supervisor_teams_view(Broken([]), "consumo") is False
    calls = []

    class Counting(Connection):
        async def fetch(self, query, *args, timeout=None):
            calls.append(query)
            return await super().fetch(query, *args, timeout=timeout)

    connection = Counting([], view=True)
    assert await dwh_roster.supervisor_teams_view(connection, "consumo")
    assert await dwh_roster.supervisor_teams_view(connection, "consumo")
    assert len(calls) == 1
