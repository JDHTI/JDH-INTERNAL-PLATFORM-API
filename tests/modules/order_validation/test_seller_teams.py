"""The sales team of each salesperson, read from the reps master."""

import pytest

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderUnavailable
from app.modules.order_validation.infrastructure.seller_teams import WarehouseSellerTeams


class _Connection:
    def __init__(self, rows=None, *, down: bool = False) -> None:
        self.rows = rows or []
        self.down = down
        self.reads = 0

    async def fetch(self, sql, *args, **kwargs):
        self.reads += 1
        if self.down:
            raise DataProviderUnavailable("down")
        assert '"consumo"."vendedores"' in sql
        return self.rows


async def test_teams_by_name_with_the_active_rep_first() -> None:
    # The query puts active reps first: a name held twice keeps the active one's team.
    connection = _Connection(
        [
            {"nombre": "MUÑOZ JARAMILLO MARIA", "equipo": "CALL CENTER  MEDELLIN", "estado": "A"},
            {"nombre": "MUNOZ JARAMILLO MARIA", "equipo": "SENIOR MEDELLIN", "estado": "I"},
            {"nombre": "FLOREZ MERCADO SUSAN", "equipo": "COSTA CARTAGENA", "estado": "A"},
        ]
    )
    source = WarehouseSellerTeams(connection)

    teams = await source.teams(["munoz  jaramillo maría", "NADIE"])

    assert teams == {"MUNOZ JARAMILLO MARIA": "CALL CENTER MEDELLIN"}
    # The master is read once and kept for a while.
    await source.teams(["FLOREZ MERCADO SUSAN"])
    assert connection.reads == 1


async def test_no_names_read_nothing() -> None:
    connection = _Connection()

    assert await WarehouseSellerTeams(connection).teams(["", "  "]) == {}
    assert connection.reads == 0


async def test_the_warehouse_down_is_reported() -> None:
    with pytest.raises(DependencyUnavailableError, match="maestro de vendedores"):
        await WarehouseSellerTeams(_Connection(down=True)).teams(["X"])


def test_the_schema_must_be_an_identifier() -> None:
    with pytest.raises(ValueError):
        WarehouseSellerTeams(_Connection(), schema="consumo; drop")
