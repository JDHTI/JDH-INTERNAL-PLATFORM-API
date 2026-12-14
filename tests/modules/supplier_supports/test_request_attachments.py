"""The proof a reviewer attaches when deciding an internal support request, over in-memory
ports."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.supplier_supports.application.internal_requests import (
    InternalRequestLinks,
    InternalRequestService,
)
from app.modules.supplier_supports.application.request_attachments import (
    InternalRequestAttachmentService,
)
from app.modules.supplier_supports.domain.attachments import FileUpload, RequestAttachment
from app.modules.supplier_supports.domain.internal_requests import APPROVED, REJECTED
from app.modules.supplier_supports.presentation.internal_requests_router import _response
from tests.modules.supplier_supports.conftest import (
    FakeDocumentStore,
    FakeLookup,
    FakeManagers,
    FixedCalendar,
    person,
)
from tests.modules.supplier_supports.test_internal_requests import (
    DESIGNATED,
    QUOTER,
    REVIEWER,
    FakeAccess,
    FakeRepository,
    ask,
)

SHOT = FileUpload("aprobacion.png", b"\x89PNG screenshot")
PDF = FileUpload("correo.pdf", b"%PDF-1.7")
APPROVE = {
    "version": 1,
    "decision": "persistente",
    "valid_from": None,
    "valid_to": None,
    "note": None,
    "items": [("1128", Decimal("0.14"))],
}


class FakeRequestAttachments:
    """Links in a dict; metadata comes from the fake document store."""

    def __init__(self, store: FakeDocumentStore) -> None:
        self.store = store
        self.links: dict[tuple[UUID, UUID], str] = {}
        # Documents a support (or anything else) also holds.
        self.held: set[UUID] = set()

    async def link_many(self, request_id, document_ids, actor, now):
        new = [(request_id, item) for item in document_ids if (request_id, item) not in self.links]
        self.links.update(dict.fromkeys(new, actor))
        return len(new)

    async def unlink(self, request_id, document_id):
        return self.links.pop((request_id, document_id), None) is not None

    async def list_for_request(self, request_id):
        found = []
        for (request, document_id), actor in self.links.items():
            if request != request_id:
                continue
            name, upload, _ = self.store.documents[document_id]
            found.append(
                RequestAttachment(
                    document_id=document_id,
                    name=name,
                    original_filename=upload.filename or "",
                    extension=(upload.filename or "x.png").rsplit(".", 1)[-1],
                    content_type="image/png",
                    size_bytes=len(upload.content),
                    uploaded_by=actor,
                    uploaded_at=datetime(2026, 12, 14, tzinfo=UTC),
                    linked_by=actor,
                    linked_at=datetime(2026, 12, 14, tzinfo=UTC),
                )
            )
        return found

    async def get_link(self, request_id, document_id):
        return next(
            (
                item
                for item in await self.list_for_request(request_id)
                if item.document_id == document_id
            ),
            None,
        )

    async def is_linked(self, document_id):
        return document_id in self.held or any(doc == document_id for _, doc in self.links)


@pytest.fixture
def repo() -> FakeRepository:  # noqa: F811 - overrides the supports repo fixture here
    return FakeRepository()


@pytest.fixture
def requests_service(repo) -> InternalRequestService:
    links = InternalRequestLinks(
        repo, FakeManagers([REVIEWER.email]), FakeManagers([DESIGNATED.email])
    )
    return InternalRequestService(repo, links, FakeAccess(), FakeLookup(), FixedCalendar())


@pytest.fixture
def links(doc_store) -> FakeRequestAttachments:
    return FakeRequestAttachments(doc_store)


@pytest.fixture
def proofs(requests_service, links, doc_store) -> InternalRequestAttachmentService:
    return InternalRequestAttachmentService(requests_service, links, doc_store, max_file_bytes=1024)


async def test_a_reviewer_attaches_the_proof_of_a_pending_request(
    proofs, requests_service, doc_store
) -> None:
    request = await ask(requests_service)

    created = await proofs.attach(REVIEWER, request.id, [SHOT, PDF], description="Correo BI")

    assert len(created) == 2 and {item.linked_by for item in created} == {REVIEWER.email}
    tags = ["apoyos", f"solicitud interna {request.number}", "proveedor 233"]
    assert doc_store.tags == [tags, tags]
    # Its author reads the request, so they see and open the proofs.
    listed = await proofs.list(QUOTER, request.id)
    assert {item.document_id for item in listed} == {item.document_id for item in created}
    attachment, link = await proofs.view(QUOTER, request.id, created[0].document_id)
    _, saved = await proofs.view(QUOTER, request.id, created[0].document_id, download=True)
    assert attachment.document_id == created[0].document_id
    assert link.url.endswith("inline") and saved.url.endswith("attachment")


async def test_the_proof_can_be_attached_after_approving_or_rejecting(
    proofs, requests_service, repo
) -> None:
    approved = await ask(requests_service, items=[("1128", Decimal("0.16"))])
    await requests_service.approve(REVIEWER, approved.id, **APPROVE)
    rejected = await ask(requests_service, items=[("8749", Decimal("0.15"))])
    await requests_service.reject(DESIGNATED, rejected.id, version=1, reason="Sin margen")
    # A supplier margin request takes them the same way.
    repo.items[rejected.id] = replace(repo.items[rejected.id], kind="proveedor")

    assert repo.items[approved.id].status == APPROVED
    assert repo.items[rejected.id].status == REJECTED
    assert len(await proofs.attach(REVIEWER, approved.id, [SHOT])) == 1
    assert len(await proofs.attach(DESIGNATED, rejected.id, [PDF])) == 1
    assert len(await proofs.list(REVIEWER, rejected.id)) == 1


async def test_only_the_reviewers_attach_or_remove(proofs, requests_service) -> None:
    request = await ask(requests_service)
    (proof,) = await proofs.attach(REVIEWER, request.id, [SHOT])

    with pytest.raises(ForbiddenError, match="Solo quien decide"):  # the author reads it
        await proofs.attach(QUOTER, request.id, [SHOT])
    with pytest.raises(ForbiddenError):
        await proofs.remove(QUOTER, request.id, proof.document_id)
    outsider = person("otro@jdh.com.co")
    with pytest.raises(NotFoundError, match="Solicitud no encontrada"):  # cannot read it
        await proofs.attach(outsider, request.id, [SHOT])
    with pytest.raises(NotFoundError):
        await proofs.list(outsider, request.id)
    with pytest.raises(NotFoundError):
        await proofs.view(outsider, request.id, proof.document_id)
    with pytest.raises(NotFoundError):
        await proofs.list(REVIEWER, uuid4())


async def test_removing_a_proof_deletes_its_file_unless_something_else_holds_it(
    proofs, requests_service, doc_store, links
) -> None:
    request = await ask(requests_service)
    first, second = await proofs.attach(REVIEWER, request.id, [SHOT, PDF])
    links.held.add(second.document_id)  # a support was linked to it from the supports folder

    await proofs.remove(DESIGNATED, request.id, first.document_id)
    await proofs.remove(DESIGNATED, request.id, second.document_id)

    assert await proofs.list(REVIEWER, request.id) == []
    assert first.document_id not in doc_store.documents
    assert second.document_id in doc_store.documents
    with pytest.raises(NotFoundError, match="no tiene ese documento"):
        await proofs.remove(REVIEWER, request.id, first.document_id)


async def test_only_the_documents_of_that_request_can_be_opened(proofs, requests_service) -> None:
    one = await ask(requests_service, items=[("1128", Decimal("0.16"))])
    other = await ask(requests_service, items=[("8749", Decimal("0.15"))])
    (proof,) = await proofs.attach(REVIEWER, one.id, [SHOT])

    with pytest.raises(NotFoundError, match="no tiene ese documento"):
        await proofs.view(REVIEWER, other.id, proof.document_id)
    with pytest.raises(NotFoundError, match="no tiene ese documento"):
        await proofs.view(REVIEWER, one.id, uuid4())


async def test_when_a_file_fails_nothing_is_kept(proofs, requests_service, doc_store) -> None:
    request = await ask(requests_service)
    doc_store.fail_on = "malo.exe"

    with pytest.raises(InvalidInputError, match="no permitido"):
        await proofs.attach(REVIEWER, request.id, [SHOT, FileUpload("malo.exe", b"x")])

    assert doc_store.documents == {}
    assert await proofs.list(REVIEWER, request.id) == []


async def test_input_rules(proofs, requests_service) -> None:
    request = await ask(requests_service)

    with pytest.raises(InvalidInputError, match="al menos un archivo"):
        await proofs.attach(REVIEWER, request.id, [])
    with pytest.raises(InvalidInputError, match="Máximo 10"):
        await proofs.attach(REVIEWER, request.id, [SHOT] * 11)


async def test_the_request_says_how_many_proofs_it_has(requests_service) -> None:
    request = await ask(requests_service)

    assert _response(request).attachments_count == 0
    assert _response(replace(request, attachments_count=2)).attachments_count == 2
