"""«Por cargar»: one SIESA file with several validated updates, marked loaded together, and the
notice to whoever asked for each one (2026-12-23)."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.quotations.application.service import LineChange
from app.modules.quotations.domain.entities import PriceListInfo, QuotationDetail
from tests.modules.quotations.conftest import (
    APPROVER,
    LIST_MANAGER,
    MAIN_MANAGER,
    MANAGER,
    NIT,
    accepted,
)
from tests.modules.quotations.test_http import BASE, client  # noqa: F401
from tests.modules.supplier_supports.conftest import TODAY, person

TOMORROW = TODAY + timedelta(days=1)


@pytest.fixture
def lister():
    return person(LIST_MANAGER)


@pytest.fixture
def two_lists(warehouse):
    warehouse.lists["20X"] = PriceListInfo("20X", "MAYORISTAS SUR", True, 1)
    warehouse.list_branch_rows["20X"] = list(warehouse.list_branch_rows["10U"])
    warehouse.list_item_rows["20X"] = list(warehouse.list_item_rows["10U"])


async def _validated_list(service, lister, approver, code, price, day=TOMORROW):
    """A list update waiting to be loaded."""

    created = await service.create_list_update(lister, price_list_id=code)
    quotation = created.quotation
    priced, _ = await service.update_lines(
        lister, quotation.id, quotation.version, [LineChange("2537", Decimal(price))]
    )
    pending = await service.confirm(
        lister,
        quotation.id,
        priced.quotation.version,
        list_action=None,
        new_list_name=None,
        activation_date=day,
    )
    detail = await service.validate(approver, quotation.id, pending.quotation.version)
    return detail.quotation


async def _validated_creation(service, advisor, approver, code, price):
    """A customer quotation that creates a list, waiting to be loaded."""

    created = await service.create(advisor, NIT, 12)
    quotation = created.quotation
    priced, _ = await service.update_lines(
        advisor, quotation.id, quotation.version, [LineChange("2537", Decimal(price))]
    )
    version = await accepted(service, advisor, quotation.id, priced.quotation.version)
    pending = await service.confirm(
        advisor,
        quotation.id,
        version,
        list_action="creacion",
        new_list_name="HOTEL",
        activation_date=TOMORROW,
    )
    detail = await service.validate(
        approver, quotation.id, pending.quotation.version, price_list_id=code
    )
    return detail.quotation


def _prices(content: bytes) -> list[tuple]:
    sheet = load_workbook(io.BytesIO(content))["Precios"]
    return list(sheet.iter_rows(min_row=2, values_only=True))


async def test_one_file_takes_every_update_with_its_own_date(
    service, lister, advisor, approver, two_lists
) -> None:
    later = TODAY + timedelta(days=5)
    south = await _validated_list(service, lister, approver, "20X", 4800, later)
    centre = await _validated_list(service, lister, approver, "10U", 4700)
    new = await _validated_creation(service, advisor, approver, "Z01", 4900)
    ids = [south.id, centre.id, new.id]

    book = await service.export_to_load(approver, ids, "xlsx")
    flat = await service.export_to_load(approver, ids, "txt")

    near, far = int(TOMORROW.strftime("%Y%m%d")), int(later.strftime("%Y%m%d"))
    assert _prices(book.content) == [
        ("10U", 2537, near, "UNID", 4700),
        ("20X", 2537, far, "UNID", 4800),
        ("Z01", 2537, near, "UNID", 4900),
    ]
    lines = flat.content.decode("ascii").split("\r\n")[:-1]
    # The new list goes first; one start and one end for the whole file.
    assert [line[7:11] for line in lines] == ["0000", "0112", "0126", "0126", "0126", "9999"]
    assert [int(line[:7]) for line in lines] == [1, 2, 3, 4, 5, 6]
    stamp = TODAY.strftime("%Y%m%d")
    assert book.filename == f"ACTUALIZACION LISTAS_{stamp}.xlsx"
    assert flat.filename == f"precios-listas-{stamp}.txt"


async def test_a_price_repeated_the_same_day_takes_the_latest_validated(
    service, lister, approver
) -> None:
    first = await _validated_list(service, lister, approver, "10U", 4700)
    second = await _validated_list(service, lister, approver, "10U", 4900)

    # Whatever the order they are asked in.
    file = await service.export_to_load(approver, [second.id, first.id], "xlsx")

    assert [row[4] for row in _prices(file.content)] == [4900]


async def test_only_who_validates_and_only_what_waits_to_be_loaded(
    service, lister, approver, two_lists
) -> None:
    ready = await _validated_list(service, lister, approver, "10U", 4700)
    draft = (await service.create_list_update(lister, price_list_id="20X")).quotation
    main = await service.create_list_update(
        person(MAIN_MANAGER), price_list_id="001", kind="principal"
    )

    with pytest.raises(ForbiddenError):
        await service.export_to_load(lister, [ready.id], "txt")
    with pytest.raises(ForbiddenError):
        await service.mark_all_uploaded(lister, [(ready.id, ready.version)])
    with pytest.raises(ConflictError, match="20X"):
        await service.export_to_load(approver, [ready.id, draft.id], "txt")
    with pytest.raises(InvalidInputError):
        await service.export_to_load(approver, [], "txt")
    with pytest.raises((InvalidInputError, ForbiddenError)):
        await service.export_to_load(approver, [main.quotation.id], "txt")


async def test_all_are_marked_loaded_or_none(
    service, repository, lister, approver, notifier, two_lists
) -> None:
    centre = await _validated_list(service, lister, approver, "10U", 4700)
    south = await _validated_list(service, lister, approver, "20X", 4800)
    notifier.sent.clear()

    with pytest.raises(ConflictError):
        await service.mark_all_uploaded(
            approver, [(centre.id, centre.version), (south.id, south.version - 1)]
        )
    assert repository.items[centre.id].quotation.status == "pendiente_carga"
    assert notifier.sent == []

    loaded = await service.mark_all_uploaded(
        approver, [(centre.id, centre.version), (south.id, south.version)]
    )

    assert [item.status for item in loaded] == ["cargada", "cargada"]
    assert {item.uploaded_by for item in loaded} == {approver.email}
    assert repository.items[south.id].quotation.version == south.version + 1
    assert [sent["params"]["quotation_id"] for sent in notifier.sent] == [
        str(centre.id),
        str(south.id),
    ]


async def test_whoever_asked_hears_that_the_list_was_loaded(
    service, lister, advisor, approver, notifier
) -> None:
    update = await _validated_list(service, lister, approver, "10U", 4700)
    quote = await _validated_creation(service, advisor, approver, "Z01", 4900)
    notifier.sent.clear()

    await service.mark_uploaded(approver, update.id, update.version)
    await service.mark_uploaded(approver, quote.id, quote.version)

    listed, quoted = notifier.sent
    assert listed["type"] == "listas.actualizacion-cargada"
    assert listed["only"] == [update.created_by_id] and listed["actor"].email == approver.email
    assert "10U" in listed["title"] and "1 referencia" in listed["summary"]
    assert TOMORROW.strftime("%d/%m/%Y") in listed["summary"]
    assert quoted["type"] == "cotizaciones.lista-cargada"
    assert quoted["only"] == [quote.created_by_id]
    assert "Z01" in quoted["title"] and "HOTEL EL BOSQUE" in quoted["title"]


async def test_who_sent_it_hears_too_when_another_person_created_it(
    service, repository, lister, approver, notifier
) -> None:
    update = await _validated_list(service, lister, approver, "10U", 4700)
    sender = uuid4()

    class People:
        async def active_emails(self):
            return {"otra@jdh.com.co": sender}

    service.people = People()
    detail = repository.items[update.id]
    repository.items[update.id] = QuotationDetail(
        replace(detail.quotation, confirmed_by="Otra@jdh.com.co"), detail.lines
    )
    notifier.sent.clear()

    await service.mark_uploaded(approver, update.id, update.version)

    assert notifier.sent[0]["only"] == [update.created_by_id, sender]


async def test_a_failed_notice_never_undoes_the_load(service, lister, approver, notifier) -> None:
    update = await _validated_list(service, lister, approver, "10U", 4700)
    notifier.down = True

    loaded = await service.mark_uploaded(approver, update.id, update.version)

    assert loaded.quotation.status == "cargada"


def test_the_combined_endpoints(client) -> None:  # noqa: F811
    app = client.app
    url = BASE
    created = client.post(url, json={"customer_nit": NIT, "window_months": 12}).json()
    item = f"{url}/{created['id']}"
    client.put(
        f"{item}/lines", json={"version": 1, "lines": [{"sku": "2537", "new_price": "4700"}]}
    )
    client.post(f"{item}/send", json={"version": 2})
    client.post(f"{item}/answer", json={"version": 3, "answer": "aceptada"})
    client.post(f"{item}/confirm", json={"version": 4})
    body = {"items": [{"id": created["id"], "version": 6}]}
    assert client.post(f"{url}/to-load/uploaded", json=body).status_code == 403
    app.dependency_overrides[get_current_principal] = lambda: person(APPROVER)
    assert client.post(f"{item}/validate", json={"version": 5}).status_code == 200

    flat = client.get(f"{url}/to-load/file.txt", params={"id": [created["id"]]})
    assert flat.status_code == 200 and flat.headers["cache-control"] == "no-store"
    assert [len(line) for line in flat.content.split(b"\r\n")] == [18, 254, 18, 0]
    assert client.get(f"{url}/to-load/file.xlsx", params={"id": [created["id"]]}).content[:2] == (
        b"PK"
    )
    assert client.get(f"{url}/to-load/file.txt").status_code == 422
    assert client.post(f"{url}/to-load/uploaded", json={"items": []}).status_code == 422

    done = client.post(f"{url}/to-load/uploaded", json=body)
    assert done.status_code == 200
    assert [(row["id"], row["status"]) for row in done.json()] == [(created["id"], "cargada")]
    assert client.post(f"{url}/to-load/uploaded", json=body).status_code == 409
    app.dependency_overrides[get_current_principal] = lambda: person(MANAGER)
