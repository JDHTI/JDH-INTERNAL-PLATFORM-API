"""WebSocket contract of the live bells, with the services overridden in the container."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.application.service import AuthenticationRequired
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.notifications.application.live import NotificationLive
from tests.modules.fakes import principal
from tests.modules.notifications.conftest import World

BASE = "/api/v1/notifications"
USER = SimpleNamespace(
    id=uuid.uuid4(),
    email="ana@jdh.com.co",
    name="Ana",
    is_active=True,
    role=SimpleNamespace(code="user"),
)
ANA = principal(USER.email, user_id=USER.id)


class StubIdentity:
    def __init__(self, settings) -> None:
        self.settings = settings

    async def current_user(self, access_token, refresh_token):
        if access_token != "valid":
            raise AuthenticationRequired
        return SimpleNamespace(user=USER, refreshed_tokens=None)


def _client(world: World, enabled: bool = True, idle: int = 60):
    settings = Settings(
        _env_file=None, ENVIRONMENT=Environment.TEST, CORS_ORIGINS="http://localhost:3000"
    )
    app = create_app(settings)
    container = app.state.container.v1_container
    live = NotificationLive(world.channel, enabled=enabled, max_per_user=2, idle_seconds=idle)
    world.service.live = live
    app.dependency_overrides[get_current_principal] = lambda: ANA
    return app, settings, container, live


@pytest.fixture
def world() -> World:
    world = World()
    world.areas.area("comercial", (ANA.user_id, "productos-alzas"))
    return world


@pytest.fixture
def client(world):
    app, settings, container, live = _client(world)
    with (
        container.identity_service.override(StubIdentity(settings)),
        container.notification_service.override(world.service),
        container.notification_live.override(live),
        TestClient(app) as test_client,
    ):
        test_client.cookie_name = settings.AUTH_ACCESS_COOKIE_NAME
        yield test_client
    app.dependency_overrides.clear()


def _connect(client, token="valid", origin="http://localhost:3000"):
    client.cookies.set(client.cookie_name, token)
    return client.websocket_connect(f"{BASE}/live", headers={"origin": origin})


def test_hello_then_the_changes_of_the_bell(client, world) -> None:
    client.portal.call(_notify, world)

    with _connect(client) as ws:
        hello = ws.receive_json()
        assert hello == {
            "type": "hello",
            "no_leidas": {"workspace": 1, "general": 0},
            "ping_every": 25,
        }
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        # A notice raised while connected arrives at once, as the feed shows it.
        client.portal.call(_notify, world, "alza:2")
        created = ws.receive_json()
        assert created["type"] == "notification.created"
        assert created["notification"]["href"] == "/comercial/maestros/productos?vista=alzas"
        feed = client.get(BASE, params={"ambito": "workspace"}).json()
        assert feed["items"][0] == created["notification"] | {
            "creada_en": feed["items"][0]["creada_en"]
        }

        # Reading in another tab reaches this one.
        assert client.patch(f"{BASE}/read", params={"ambito": "workspace"}).status_code == 204
        assert ws.receive_json() == {
            "type": "notification.read",
            "id": None,
            "ambito": "workspace",
        }


async def _notify(world: World, key: str = "alza:1") -> None:
    await world.service.notify("costos.alza-aprobada", key=key, title="Alza de precios")


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [({"token": "expired"}, 4401), ({"origin": "https://evil.test"}, 4403)],
)
def test_refusals_carry_a_close_code(client, kwargs, code) -> None:
    with pytest.raises(WebSocketDisconnect) as refused:
        with _connect(client, **kwargs) as ws:
            ws.receive_json()
    assert refused.value.code == code


def test_a_user_holds_a_limited_number_of_tabs(client) -> None:
    with _connect(client) as first, _connect(client) as second:
        first.receive_json()
        second.receive_json()
        with pytest.raises(WebSocketDisconnect) as refused:
            with _connect(client) as third:
                third.receive_json()
        assert refused.value.code == 4429
    # Closing the tabs frees the slots.
    with _connect(client) as again:
        assert again.receive_json()["type"] == "hello"


def test_off_refuses_the_socket_and_idle_ones_are_closed(world) -> None:
    for enabled, idle, code in ((False, 60, 4503), (True, 1, 4408)):
        app, settings, container, live = _client(world, enabled=enabled, idle=idle)
        with (
            container.identity_service.override(StubIdentity(settings)),
            container.notification_service.override(world.service),
            container.notification_live.override(live),
            TestClient(app) as test_client,
        ):
            test_client.cookie_name = settings.AUTH_ACCESS_COOKIE_NAME
            with pytest.raises(WebSocketDisconnect) as closed:
                with _connect(test_client) as ws:
                    if enabled:
                        assert ws.receive_json()["type"] == "hello"
                    ws.receive_json()
            assert closed.value.code == code
