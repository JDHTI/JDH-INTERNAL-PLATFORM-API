"""The dwh-api client of the sequences, against a fake transport (contract of DWH #178)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.core.errors import DependencyUnavailableError, NotFoundError
from app.modules.masters_refresh.domain.entities import DwhState
from app.modules.masters_refresh.infrastructure.dwh_api import DwhSequenceClient


def client(handler) -> DwhSequenceClient:
    return DwhSequenceClient("http://dwh-api/", "key", transport=httpx.MockTransport(handler))


async def test_launch_sends_the_key_and_reads_the_202() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = {"secuencia": "productos_maestro", "solicitada_at": "2026-12-07T21:30:05Z"}
        return httpx.Response(202, json={**body, "estado": "en_cola"})

    result = await client(handler).launch("productos_maestro")

    assert result.accepted
    assert result.solicitada_at == datetime(2026, 12, 7, 21, 30, 5, tzinfo=UTC)
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/secuencias/productos_maestro/lanzar"
    assert seen[0].headers["X-API-Key"] == "key"


async def test_the_409_says_which_sequence_is_in_course() -> None:
    def other(request: httpx.Request) -> httpx.Response:
        detail = {
            "secuencia": "productos_maestro",
            "motivo": "x",
            "en_curso": ["clientes_vendedor"],
        }
        return httpx.Response(409, json={"detail": detail})

    refused = await client(other).launch("productos_maestro")

    assert not refused.accepted and refused.blocked_by_other("productos_maestro")
    bare = await client(lambda r: httpx.Response(409, text="busy")).launch("clientes_vendedor")
    assert bare.en_curso == ("clientes_vendedor",) and not bare.blocked_by_other(
        "clientes_vendedor"
    )


async def test_state_reads_the_contract() -> None:
    body = {
        "secuencia": "clientes_vendedor",
        "estado": "corriendo",
        "fase": "transformacion",
        "solicitada_at": "2026-12-07T16:30:00-05:00",
        "inicio": "2026-12-07T16:30:02-05:00",
        "datos_listos": None,
        "duracion_tipica_s": "840",
        "systemd_disponible": True,
    }

    state = await client(lambda r: httpx.Response(200, json=body)).state("clientes_vendedor")

    assert state.estado is DwhState.CORRIENDO and state.busy and state.fase == "transformacion"
    assert state.solicitada_at == datetime(2026, 12, 7, 21, 30, tzinfo=UTC)
    assert state.datos_listos is None and state.duracion_tipica_s == 840


async def test_errors_are_mapped() -> None:
    with pytest.raises(NotFoundError):
        await client(lambda r: httpx.Response(404, json={})).launch("otra")
    with pytest.raises(DependencyUnavailableError, match="503"):
        await client(lambda r: httpx.Response(503, json={"detail": "polkit"})).launch("x")
    with pytest.raises(DependencyUnavailableError, match="estado desconocido"):
        await client(lambda r: httpx.Response(200, json={"estado": "raro"})).state("x")

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(DependencyUnavailableError, match="contactar"):
        await client(down).state("x")
    with pytest.raises(DependencyUnavailableError, match="configurado"):
        await DwhSequenceClient("").state("x")
