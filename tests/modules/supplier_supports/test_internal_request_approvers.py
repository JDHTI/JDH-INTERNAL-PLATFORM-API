"""Margin requests assigned to a coordinator or director (2026-12-16), over in-memory ports."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.supplier_supports.application.internal_requests import (
    InternalRequestLinks,
    InternalRequestService,
)
from app.modules.supplier_supports.domain.internal_requests import APPROVED, REJECTED, Approver
from app.modules.supplier_supports.presentation.internal_requests_router import _response
from tests.modules.supplier_supports.conftest import (
    FakeLookup,
    FakeManagers,
    FixedCalendar,
    person,
)
from tests.modules.supplier_supports.test_internal_requests import (
    QUOTATION_ID,
    QUOTER,
    REVIEWER,
    FakeAccess,
    FakeRepository,
)

D = Decimal
COORDINATOR = person("juan.rojas@jdh.com.co")
OTHER_COORDINATOR = person("edna.mercado@jdh.com.co")
ROBERTO = person("roberto.montoya@jdh.com.co")
ADMIN = person("ti@jdh.com.co", admin=True)
PLAIN_COORDINATOR = person("coordinador.comercial@jdh.com.co")
JOHAN = person("johan.mazo@jdh.com.co")
DECISION = {
    "version": 1,
    "decision": "persistente",
    "valid_from": None,
    "valid_to": None,
    "note": None,
    "items": [("1128", D("0.14"))],
}


class FakeApprovers:
    def __init__(self) -> None:
        self.rows = [
            Approver(
                "8104570",
                "ROJAS CHAVARRIA JUAN CARLOS",
                COORDINATOR.email,
                "Coordinador y Director",
            ),
            Approver("1128047564", "MERCADO PEREIRA EDNA LUZ", OTHER_COORDINATOR.email, "Director"),
            Approver("98536070", "MONTOYA LARREA ROBERTO LUIS", ROBERTO.email, "Director"),
            # Without an e-mail nobody could be told or decide: left out.
            Approver("1094934642", "RESTREPO MONTOYA TANIA MELISA", None, "Director"),
            # Coordinators do not approve (2026-12-16): left out.
            Approver(
                "43483855", "GIRALDO MAZO LADY YOHANA", PLAIN_COORDINATOR.email, "Coordinador"
            ),
        ]

    async def approvers(self):
        return list(self.rows)

    async def suggested(self, customer_nit):
        return "8104570" if customer_nit == "800116299" else None


class FakePeople:
    async def active_emails(self):
        return {
            COORDINATOR.email: COORDINATOR.user_id,
            ROBERTO.email: ROBERTO.user_id,
            QUOTER.email: QUOTER.user_id,
        }

    async def active_admin_ids(self):
        return [ADMIN.user_id, QUOTER.user_id]


class FakeBell:
    def __init__(self, fail: bool = False) -> None:
        self.rings: list[tuple] = []
        self.fail = fail

    async def ring(self, user_ids, key, title, summary, path):
        if self.fail:
            raise RuntimeError("push down")
        self.rings.append((user_ids, key, title, summary, path))


@pytest.fixture
def repo() -> FakeRepository:  # noqa: F811 - the requests repository
    return FakeRepository()


@pytest.fixture
def bell() -> FakeBell:
    return FakeBell()


def service_with(repo, bell) -> InternalRequestService:
    links = InternalRequestLinks(
        repo,
        FakeManagers([REVIEWER.email]),
        FakeManagers(),
        reviewer_emails=[" Johan.Mazo@jdh.com.co"],
    )
    return InternalRequestService(
        repo,
        links,
        FakeAccess(),
        FakeLookup(),
        FixedCalendar(),
        approvers=FakeApprovers(),
        people=FakePeople(),
        bell=bell,
        admins_decide_emails=["Roberto.Montoya@jdh.com.co"],
        approver_area_slug="comercial",
        admin_area_slug="bi",
    )


@pytest.fixture
def service(repo, bell) -> InternalRequestService:
    return service_with(repo, bell)


async def ask(service, approver_code, **changes):
    values = {
        "version": 7,
        "supplier_code": "233",
        "requested_for": None,
        "agreed_with": "Gerente Familia",
        "reason": "Cliente negoció el 14 %",
        "items": [("1128", D("0.14"))],
        "approver_code": approver_code,
    }
    values.update(changes)
    return await service.create(QUOTER, QUOTATION_ID, **values)


async def test_the_options_are_the_master_with_e_mail_and_the_customer_coordinator(
    service,
) -> None:
    options, suggested = await service.approver_options(QUOTER, "800116299")

    assert [item.code for item in options] == ["8104570", "1128047564", "98536070"]
    assert suggested == "8104570"
    roberto = next(item for item in options if item.code == "98536070")
    assert roberto.admins_decide and not roberto.decides
    assert (await service.approver_options(QUOTER, "900000000"))[1] is None
    with pytest.raises(ForbiddenError):
        await service.approver_options(person("nadie@jdh.com.co"))


async def test_the_assigned_coordinator_is_told_sees_and_decides_it(service, bell) -> None:
    request = await ask(service, "8104570")

    assert request.approver is not None and request.approver.name.startswith("ROJAS")
    assert bell.rings == [
        (
            [COORDINATOR.user_id],
            f"internal-request:{request.id}:asignada",
            "Solicitud de margen #1 por decidir",
            f"{QUOTER.email} pide margen para LIMPIEZA Y MANTENIMIENTO DE ANTIOQUIA SAS: "
            "1 referencia de FAMILIA SANCELA.",
            "/comercial/solicitudes-apoyos",
        )
    ]
    assert (await service.permissions(COORDINATOR))["can_review_assigned"] is True
    page, total = await service.search(COORDINATOR, mine=False, assigned=True, status="pendiente")
    assert total == 1 and page[0].id == request.id
    assert await service.decidable(COORDINATOR, page) == {request.id}
    assert _response(page[0], True).approver.code == "8104570"
    assert (await service.get(COORDINATOR, request.id)).id == request.id

    approved = await service.approve(COORDINATOR, request.id, **DECISION)
    assert approved.status == APPROVED and approved.decided_by == COORDINATOR.email


async def test_another_coordinator_neither_sees_nor_decides_it(service) -> None:
    request = await ask(service, "8104570")

    page, total = await service.search(OTHER_COORDINATOR, mine=False, assigned=True)
    assert total == 0 and page == []
    with pytest.raises(NotFoundError):
        await service.get(OTHER_COORDINATOR, request.id)
    with pytest.raises(ForbiddenError):
        await service.approve(OTHER_COORDINATOR, request.id, **DECISION)
    with pytest.raises(ForbiddenError):
        await service.reject(OTHER_COORDINATOR, request.id, version=1, reason="No aplica")


async def test_bi_still_decides_an_assigned_request(service) -> None:
    request = await ask(service, "8104570")

    assert await service.decidable(REVIEWER, [request]) == {request.id}
    rejected = await service.reject(REVIEWER, request.id, version=1, reason="Sin soporte")
    assert rejected.status == REJECTED


async def test_johan_mazo_decides_every_request_as_bi(service) -> None:
    request = await ask(service, "1128047564")

    assert (await service.permissions(JOHAN))["can_review_internal"] is True
    page, total = await service.search(JOHAN, mine=False, status="pendiente")
    assert total == 1 and await service.decidable(JOHAN, page) == {request.id}
    assert (await service.approve(JOHAN, request.id, **DECISION)).status == APPROVED


async def test_a_coordinator_is_neither_offered_nor_decides(service) -> None:
    options, _ = await service.approver_options(QUOTER)

    assert "43483855" not in {item.code for item in options}
    with pytest.raises(InvalidInputError, match="directores"):
        await ask(service, "43483855")
    assert (await service.permissions(PLAIN_COORDINATOR))["can_review_assigned"] is False


async def test_the_administrators_decide_the_requests_of_roberto_montoya(service, bell) -> None:
    request = await ask(service, "98536070")

    # The administrators are told (the one who asked is never told), on BI's page.
    assert bell.rings[0][0] == [ADMIN.user_id] and bell.rings[0][4] == "/bi/solicitudes-apoyos"
    assert request.approver.admins_decide
    assert (await service.permissions(ROBERTO))["can_review_assigned"] is False
    with pytest.raises(ForbiddenError):
        await service.search(ROBERTO, mine=False, assigned=True)
    with pytest.raises(ForbiddenError):
        await service.approve(ROBERTO, request.id, **DECISION)
    assert (await service.approve(ADMIN, request.id, **DECISION)).status == APPROVED


async def test_an_unknown_approver_is_refused_and_none_keeps_bi(service, bell) -> None:
    with pytest.raises(InvalidInputError, match="aprobador"):
        await ask(service, "1094934642")  # no e-mail in the master
    request = await ask(service, None)
    assert request.approver is None and bell.rings == []
    assert await service.decidable(COORDINATOR, [request]) == set()


async def test_a_failed_notice_keeps_the_request(repo) -> None:
    service = service_with(repo, FakeBell(fail=True))

    request = await ask(service, "8104570")

    assert request.id in repo.items


async def test_a_direct_request_takes_its_approver(service, bell) -> None:
    request = await service.create_direct(
        QUOTER,
        customer_nit="800116299",
        requested_for=None,
        agreed_with="Gerente",
        reason="Negociación",
        items=[("1128", D("0.10"))],
        approver_code="8104570",
    )

    assert request.approver.code == "8104570" and request.quotation_id is None
    assert bell.rings[0][0] == [COORDINATOR.user_id]
