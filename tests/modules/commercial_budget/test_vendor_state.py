"""The template reads each person's teams by role, in the master's order (2026-12-16)."""

from __future__ import annotations

import pytest

from app.modules.commercial_budget.infrastructure.vendor_state import WarehouseVendorState
from app.modules.salespeople.infrastructure import dwh_roster

SUPERVISOR = {
    "nit": "43483855",
    "nombre": "GIRALDO MAZO LADY YOHANA",
    "equipo": "JUNIOR MEDELLIN",
    "regional": "ANTIOQUIA",
    "correo": None,
    "celular": None,
    "coordinador": True,
    "director": False,
}


class Connection:
    def __init__(self, view: bool, ordered: bool) -> None:
        self.view, self.ordered = view, ordered
        self.queries: list[str] = []

    async def fetch(self, query, *args, timeout=None):
        self.queries.append(query)
        if "to_regclass" in query:
            return [{"found": self.view}]
        if "information_schema.columns" in query:
            return [{"found": self.ordered}]
        if "supervisor_equipos" in query:
            return [
                {
                    "nit": "43483855",
                    "rol": "Coordinador",
                    "equipos": ["CALL CENTER MEDELLIN", "JUNIOR MEDELLIN"],
                }
            ]
        if "supervisores" in query:
            return [SUPERVISOR]
        return []


@pytest.fixture(autouse=True)
def _fresh_view_cache():
    dwh_roster._views.clear()
    yield
    dwh_roster._views.clear()


@pytest.mark.parametrize(("ordered", "order"), [(True, "l.orden, l.equipo"), (False, "l.equipo")])
async def test_the_teams_come_by_role_in_the_masters_order(ordered, order) -> None:
    connection = Connection(view=True, ordered=ordered)

    data = await WarehouseVendorState(connection).template()

    (person,) = data.supervisors
    assert person.coordinator_teams == ("CALL CENTER MEDELLIN", "JUNIOR MEDELLIN")
    assert person.director_teams == ()
    query = next(item for item in connection.queries if "array_agg" in item)
    assert f"order by {order})" in query


async def test_without_the_view_a_coordinator_keeps_their_one_team() -> None:
    connection = Connection(view=False, ordered=False)

    data = await WarehouseVendorState(connection).template()

    (person,) = data.supervisors
    assert person.team == "JUNIOR MEDELLIN" and person.coordinator_teams == ()
    assert not any("array_agg" in item for item in connection.queries)
