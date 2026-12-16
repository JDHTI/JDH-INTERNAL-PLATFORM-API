"""Supporting documents of internal support requests (see ``domain/internal_requests.py``).

When a reviewer approves or rejects a request (JDH margin exception or supplier margin
request) they may attach the proof of the decision: the e-mail, the supplier's letter... It is
optional and stays on the request only (the supports an approval creates do not get it). The
files go to the same supports folder of the document manager as the supports' proofs.

- **Upload / remove**: whoever decides internal requests, while the request is pending or after
  it was decided (the UI uploads right after approving).
- **List / open**: the request's author and the reviewers, like the request itself.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_supports.application.attachments import BASE_TAG, MAX_FILES
from app.modules.supplier_supports.application.internal_requests import InternalRequestService
from app.modules.supplier_supports.domain.attachments import (
    FileUpload,
    RequestAttachment,
    ViewLink,
)
from app.modules.supplier_supports.domain.internal_requests import InternalRequest
from app.modules.supplier_supports.domain.ports import (
    RequestAttachmentRepository,
    SupportDocumentStore,
)

logger = logging.getLogger(__name__)


class InternalRequestAttachmentService:
    """Store the proof of a decision and link it to the internal request."""

    def __init__(
        self,
        requests: InternalRequestService,
        attachments: RequestAttachmentRepository,
        store: SupportDocumentStore,
        max_file_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        """Create the service.

        Args:
            requests (InternalRequestService): Reads the request with the caller's access and
                tells who reviews.
            attachments (RequestAttachmentRepository): Persistence of the links.
            store (SupportDocumentStore): The document manager's supports folder.
            max_file_bytes (int): Largest file read from a request (the document manager
                still applies its own limit and file types).
        """

        self.requests = requests
        self.attachments = attachments
        self.store = store
        self.max_file_bytes = max_file_bytes

    async def _decidable(self, principal: Principal, request_id: UUID) -> InternalRequest:
        """The request, when the caller is one of the reviewers who decide it.

        Raises:
            NotFoundError: The request does not exist or the caller cannot read it.
            ForbiddenError: The caller reads it (its author) but does not decide requests.
        """

        request = await self.requests.get(principal, request_id)
        if not await self.requests.links.can_decide(principal, request):
            raise ForbiddenError(
                "Solo quien decide las solicitudes de apoyo interno puede adjuntar o quitar "
                "soportes"
            )
        return request

    async def attach(
        self,
        principal: Principal,
        request_id: UUID,
        files: Sequence[FileUpload],
        *,
        description: str | None = None,
    ) -> list[RequestAttachment]:
        """Store files in the supports folder and link them to the request. Everything or
        nothing: when something fails, the files this call stored are removed.

        Args:
            principal (Principal): The caller; must decide internal requests.
            request_id (UUID): The request, pending or already decided.
            files (Sequence[FileUpload]): The proofs (screenshots, PDFs, e-mails...).
            description (str | None): Shared by the stored documents.

        Returns:
            list[RequestAttachment]: The documents this call linked.

        Raises:
            NotFoundError: The request does not exist or the caller cannot read it.
            ForbiddenError: The caller does not decide internal requests.
            InvalidInputError: No file, or more than the limit.
        """

        request = await self._decidable(principal, request_id)
        if not files:
            raise InvalidInputError("Agrega al menos un archivo")
        if len(files) > MAX_FILES:
            raise InvalidInputError(f"Máximo {MAX_FILES} archivos por carga")
        tags = [
            BASE_TAG,
            f"solicitud interna {request.number}",
            f"proveedor {request.supplier_code}",
        ]
        uploaded: list[UUID] = []
        try:
            for upload in files:
                document = await self.store.store(
                    principal, upload, name=None, description=description, tags=tags
                )
                uploaded.append(document.id)
            await self.attachments.link_many(
                request.id, uploaded, principal.email, datetime.now(UTC)
            )
        except Exception:
            for document_id in uploaded:
                with contextlib.suppress(Exception):
                    await self.store.discard(principal, document_id)
            raise
        new = set(uploaded)
        return [
            item
            for item in await self.attachments.list_for_request(request.id)
            if item.document_id in new
        ]

    async def list(self, principal: Principal, request_id: UUID) -> list[RequestAttachment]:
        """The documents backing a request: its author or a reviewer.

        Raises:
            NotFoundError: The request does not exist or the caller cannot read it.
        """

        request = await self.requests.get(principal, request_id)
        return await self.attachments.list_for_request(request.id)

    async def view(
        self, principal: Principal, request_id: UUID, document_id: UUID, *, download: bool = False
    ) -> tuple[RequestAttachment, ViewLink]:
        """A temporary link to open a document of a request (or to save it, with ``download``).

        Whoever reads the request opens its proofs: the document must be linked to that request,
        and the document manager's area membership is not asked.

        Raises:
            NotFoundError: The request does not exist, the caller cannot read it or it does not
                have that document.
        """

        request = await self.requests.get(principal, request_id)
        attachment = await self.attachments.get_link(request.id, document_id)
        if attachment is None:
            raise NotFoundError("La solicitud no tiene ese documento")
        link = await self.store.view_link(principal, document_id, inline=not download)
        return attachment, link

    async def remove(self, principal: Principal, request_id: UUID, document_id: UUID) -> None:
        """Take a document off a request. The file is deleted from the document manager too,
        unless a support or another request still holds it.

        Raises:
            NotFoundError: The request does not exist, the caller cannot read it or it does not
                have that document.
            ForbiddenError: The caller does not decide internal requests.
        """

        request = await self._decidable(principal, request_id)
        if not await self.attachments.unlink(request.id, document_id):
            raise NotFoundError("La solicitud no tiene ese documento")
        if await self.attachments.is_linked(document_id):
            return
        try:
            await self.store.discard(principal, document_id)
        except Exception:  # the link is gone; an orphan file is not worth failing the call
            logger.warning("Could not delete the request document %s", document_id, exc_info=True)


__all__ = ["InternalRequestAttachmentService"]
