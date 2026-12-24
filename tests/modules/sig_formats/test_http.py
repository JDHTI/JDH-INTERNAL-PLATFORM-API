"""HTTP contract of ``/api/v1/formats`` with the real permission gates."""

from __future__ import annotations

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from tests.modules.sig_formats.conftest import (
    ENVIRONMENTAL_LEADER,
    GRANTS,
    INSPECTOR,
    OUTSIDER,
    READER,
    SST_LEADER,
    TODAY,
    FakeAreas,
    build_service,
    load_definition,
    person,
)
from tests.modules.sig_formats.samples import sample

REAL_PERMISSION_GATES = True
BASE = "/api/v1/formats"


@pytest.fixture
def client():
    areas = FakeAreas(GRANTS)
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    container = app.state.container
    with (
        container.v1_container.area_service.override(areas),
        container.v1_container.sig_format_service.override(build_service(areas=areas)),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def _as(client: TestClient, email: str) -> None:
    client.app.dependency_overrides[get_current_principal] = lambda: person(email)


def _body() -> dict:
    header, sections = sample(load_definition("P.26.F.07", "02"))
    return {"inspected_on": TODAY.isoformat(), "header": header, "sections": sections}


def test_an_inspector_fills_from_the_phone_and_a_reader_consults(client) -> None:
    _as(client, INSPECTOR)
    assert client.get(f"{BASE}/permissions").json() == {
        "can_read": True,
        "can_register": True,
        "can_manage": False,
    }
    menu = client.get(BASE).json()
    assert [item["slug"] for item in menu][:2] == ["extintores", "botiquin-camilla"]
    assert menu[0]["code"] == "P.26.F.01" and menu[0]["version"] == "03"
    assert menu[0]["category_label"] == "Inspecciones" and menu[0]["can_import"] is True
    detail = client.get(f"{BASE}/techos-estructura").json()
    assert detail["definition"]["code"] == "P.26.F.07"
    assert detail["versions"][0]["is_current"] is True
    assert client.get(f"{BASE}/sites").json() == ["Bogotá", "Medellín"]

    created = client.post(f"{BASE}/techos-estructura/inspections", json=_body())
    assert created.status_code == 201, created.text
    inspection = created.json()
    assert inspection["consecutive"] == "P.26.F.07-00001"
    assert inspection["registered_by_email"] == INSPECTOR
    attached = client.post(
        f"{BASE}/inspections/{inspection['id']}/files",
        files={"file": ("foto.jpg", b"jpeg", "image/jpeg")},
    )
    assert attached.status_code == 201 and attached.json()["kind"] == "soporte"
    invalid = client.post(f"{BASE}/techos-estructura/inspections", json={**_body(), "header": {}})
    assert invalid.status_code == 422

    _as(client, READER)
    found = client.get(f"{BASE}/inspections/{inspection['id']}").json()
    assert found["format"]["slug"] == "techos-estructura"
    assert found["definition"]["version"] == "02"
    assert found["can_attach"] is False and len(found["file_list"]) == 1
    listed = client.get(f"{BASE}/techos-estructura/inspections").json()
    assert listed["total"] == 1 and listed["items"][0]["files"] == 1
    assert client.get(f"{BASE}/inspections", params={"site": "Bogotá"}).json()["total"] == 1
    exported = client.get(f"{BASE}/inspections/{inspection['id']}/workbook")
    assert exported.status_code == 200
    assert load_workbook(BytesIO(exported.content)).active["H7"].value == "Bogotá"
    template = client.get(f"{BASE}/extintores/template")
    assert template.status_code == 200
    assert "P.26.F.01" in template.headers["content-disposition"]
    # Reading is not registering.
    assert client.post(f"{BASE}/techos-estructura/inspections", json=_body()).status_code == 403


def test_the_management_key_imports_and_voids(client) -> None:
    _as(client, INSPECTOR)
    inspection = client.post(f"{BASE}/techos-estructura/inspections", json=_body()).json()
    assert (
        client.post(f"{BASE}/inspections/{inspection['id']}/void", json={"reason": "Duplicada"})
    ).status_code == 403
    template = client.get(f"{BASE}/techos-estructura/template").content
    upload = {"file": ("techos.xlsx", template, "application/octet-stream")}
    assert client.post(f"{BASE}/techos-estructura/imports/preview", files=upload).status_code == 403

    _as(client, SST_LEADER)
    voided = client.post(
        f"{BASE}/inspections/{inspection['id']}/void", json={"reason": "Duplicada"}
    )
    assert voided.status_code == 200 and voided.json()["void_reason"] == "Duplicada"
    empty = client.post(f"{BASE}/techos-estructura/imports/preview", files=upload)
    assert empty.status_code == 422  # an empty sheet holds no inspection
    stored = client.put(f"{BASE}/techos-estructura/template", files=upload)
    assert stored.status_code == 200 and stored.json()["template_filename"] == "techos.xlsx"
    assert client.get(f"{BASE}/techos-estructura/imports").json() == []


def test_the_indicator_of_ambiental_comes_from_its_weighings(client) -> None:
    _as(client, ENVIRONMENTAL_LEADER)
    menu = client.get(BASE, params={"area": "ambiental"}).json()
    assert {item["area_slug"] for item in menu} == {"ambiental"} and len(menu) == 9
    assert [item["slug"] for item in menu if item["kind"] == "indicador"] == ["indicador-residuos"]
    assert client.get(BASE, params={"area": "sst"}).status_code == 403
    assert client.get(f"{BASE}/extintores").status_code == 403
    detail = client.get(f"{BASE}/residuos-no-peligrosos").json()
    assert detail["can_register"] is True and detail["can_manage"] is True

    row = {
        "area": "Oficina (O)",
        "residuo": "Papel (P)",
        "clasificacion": "Aprovechable (AP)",
        "peso_kg": 7.5,
        "realizado_por": "Ana",
    }
    created = client.post(
        f"{BASE}/residuos-no-peligrosos/inspections",
        json={
            "inspected_on": TODAY.isoformat(),
            "header": {"sede": "Funza", "verificado_por": "Ana"},
            "sections": {"residuos": [row]},
        },
    )
    assert created.status_code == 201, created.text
    found = client.get(f"{BASE}/indicador-residuos/indicator").json()
    assert found["totals"]["total_kg"] == "7.5" and found["totals"]["aprovechable_pct"] == "100.00"
    assert found["rows"][0]["residues"] == {"aprovechable": ["Papel (P)"]}
    assert found["sources"][0] == {
        "code": "P.34.F.01",
        "slug": "residuos-no-peligrosos",
        "short_name": "Residuos no peligrosos",
        "inspections": 1,
    }
    sheet = client.get(f"{BASE}/indicador-residuos/indicator/workbook", params={"site": "Funza"})
    assert sheet.status_code == 200
    assert load_workbook(BytesIO(sheet.content)).worksheets[0]["F14"].value == 7.5


def test_without_a_key_the_module_is_closed_but_permissions_answer(client) -> None:
    _as(client, OUTSIDER)
    assert client.get(f"{BASE}/permissions").json() == {
        "can_read": False,
        "can_register": False,
        "can_manage": False,
    }
    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/extintores").status_code == 403
    assert client.get(f"{BASE}/inspections").status_code == 403
