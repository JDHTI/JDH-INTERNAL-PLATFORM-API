"""Delegación de clientes over HTTP with the real permission gates."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal

REAL_PERMISSION_GATES = True
BASE = "/api/v1/customer-delegations"
TODAY = "2026-12-21"


@pytest.fixture
def client(world):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    world.caller = world.admin
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.customer_delegation_service.override(world.service),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def _classify(client, world, email: str, classification=None):
    return client.post(
        f"{BASE}/users",
        json={
            "email": email,
            "classification_id": str((classification or world.supernumerario).id),
            "valid_from": TODAY,
        },
    )


def test_without_the_key_nothing_opens_but_permissions_and_me(client, world) -> None:
    world.caller = world.member("bi", "otro@jdh.com.co", [("cotizador", "read")])

    for path in ("/classifications", "/users", "/sellers", "/history"):
        assert client.get(f"{BASE}{path}").status_code == 403, path
    assert _classify(client, world, "otro@jdh.com.co").status_code == 403
    assert client.get(f"{BASE}/permissions").json() == {"can_read": False, "can_manage": False}
    assert client.get(f"{BASE}/me").json() == {
        "classification": None,
        "valid_until": None,
        "sellers": [],
    }


def test_with_read_everything_shows_and_nothing_changes(client, world) -> None:
    world.advisor("supernumeraria@jdh.com.co")
    world.caller = world.member("bi", "lector@jdh.com.co", [("delegacion-clientes", "read")])

    assert client.get(f"{BASE}/permissions").json() == {"can_read": True, "can_manage": False}
    assert client.get(f"{BASE}/classifications").status_code == 200
    assert client.get(f"{BASE}/users").status_code == 200
    assert _classify(client, world, "supernumeraria@jdh.com.co").status_code == 403
    created = client.post(
        f"{BASE}/classifications", json={"name": "Otra", "access_level": "assigned"}
    )
    assert created.status_code == 403
    assert client.delete(f"{BASE}/users/{world.admin.user_id}").status_code == 403


def test_a_director_of_comercial_manages_without_the_key(client, world) -> None:
    world.advisor("supernumeraria@jdh.com.co")
    world.caller = world.member(
        "comercial", "director@jdh.com.co", [("comercial-director", "manage")], "Director"
    )

    assert client.get(f"{BASE}/permissions").json() == {"can_read": True, "can_manage": True}
    assert _classify(client, world, "supernumeraria@jdh.com.co").status_code == 201


def test_a_coordinator_without_the_key_is_refused(client, world) -> None:
    world.caller = world.member(
        "comercial", "coordinador@jdh.com.co", [("cotizador", "manage")], "Coordinador"
    )

    assert client.get(f"{BASE}/users").status_code == 403


def test_classify_by_email_change_delegate_and_end(client, world) -> None:
    person = world.advisor("supernumeraria@jdh.com.co")
    world.caller = world.leader("comercial", "lider@jdh.com.co")

    created = _classify(client, world, "supernumeraria@jdh.com.co")
    assert created.status_code == 201
    body = created.json()
    assert body["user"] == {
        "id": str(person.user_id),
        "name": "supernumeraria@jdh.com.co",
        "email": "supernumeraria@jdh.com.co",
        "is_active": True,
    }
    assert body["classification"]["access_level"] == "assigned"
    assert body["status"] == "vigente" and body["valid_until"] is None
    assert body["has_quoter_access"] is True and body["warnings"] == []

    again = _classify(client, world, "supernumeraria@jdh.com.co", world.reemplazo)
    assert again.status_code == 409
    assert "ya tiene una clasificación vigente" in again.json()["detail"]
    assert _classify(client, world, "nadie@jdh.com.co").status_code == 404

    stranger = world.advisor("sin.clasificar@jdh.com.co")
    put = {"classification_id": str(world.reemplazo.id), "valid_from": TODAY}
    assert client.put(f"{BASE}/users/{stranger.user_id}", json=put).status_code == 404
    changed = client.put(f"{BASE}/users/{person.user_id}", json=put)
    assert changed.status_code == 200
    assert changed.json()["classification"]["name"] == "Reemplazo"

    delegated = client.post(
        f"{BASE}/users/{person.user_id}/delegations",
        json={"seller_codes": ["0052"], "valid_from": TODAY, "valid_until": "2026-12-31"},
    )
    assert delegated.status_code == 201
    [row] = delegated.json()
    assert (row["seller_code"], row["seller_name"], row["status"]) == (
        "0052",
        "GOMEZ JUAN",
        "vigente",
    )
    clash = client.post(
        f"{BASE}/users/{person.user_id}/delegations",
        json={"seller_codes": ["0052"], "valid_from": TODAY, "valid_until": TODAY},
    )
    assert clash.status_code == 409

    patched = client.patch(f"{BASE}/delegations/{row['id']}", json={"valid_until": "2027-01-05"})
    assert patched.status_code == 200 and patched.json()["valid_until"] == "2027-01-05"
    listed = client.get(f"{BASE}/users").json()
    assert [s["seller_code"] for s in listed["items"][0]["active_sellers"]] == ["0052"]

    assert client.delete(f"{BASE}/delegations/{row['id']}").status_code == 204
    assert client.delete(f"{BASE}/delegations/{row['id']}").status_code == 409
    assert client.delete(f"{BASE}/users/{person.user_id}").status_code == 204
    assert client.get(f"{BASE}/users").json()["total"] == 0
    log = client.get(f"{BASE}/history", params={"user_id": str(person.user_id)}).json()
    assert log["items"][0]["action"] == "user_classification_ended"


def test_the_level_of_a_classification_is_fixed(client, world) -> None:
    world.caller = world.leader("bi", "lider.bi@jdh.com.co")

    made = client.post(
        f"{BASE}/classifications",
        json={"name": "Práctica", "access_level": "assigned", "description": "Practicantes"},
    )
    assert made.status_code == 201 and made.json()["key"] == "practica"
    path = f"{BASE}/classifications/{made.json()['id']}"
    assert client.patch(path, json={"access_level": "all"}).status_code == 409
    off = client.patch(path, json={"is_active": False, "description": None})
    assert off.status_code == 200
    assert off.json()["is_active"] is False and off.json()["description"] is None
    names = [item["name"] for item in client.get(f"{BASE}/classifications").json()]
    assert "Práctica" not in names
    every = client.get(f"{BASE}/classifications", params={"include_inactive": True}).json()
    assert "Práctica" in [item["name"] for item in every]
