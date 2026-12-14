"""PostgreSQL repository for the links between internal support requests and documents."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.infrastructure.database import Database
from app.modules.documents.infrastructure.models import DocumentModel
from app.modules.supplier_supports.domain.attachments import RequestAttachment
from app.modules.supplier_supports.infrastructure.models import (
    InternalSupportRequestDocumentModel,
    SupplierSupportAttachmentModel,
)

L = InternalSupportRequestDocumentModel
S = SupplierSupportAttachmentModel


class SqlAlchemyRequestAttachmentRepository:
    """Request-document links, one short-lived session per operation."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared database resource.
        """

        self.database = database

    async def link_many(
        self, request_id: UUID, document_ids: Sequence[UUID], actor: str, now: datetime
    ) -> int:
        """Link the documents to the request in one transaction; known links are kept.

        Returns:
            int: How many links were new.
        """

        if not document_ids:
            return 0
        async with self.database.session_factory() as session:
            result = await session.execute(
                insert(L)
                .values(
                    [
                        {
                            "request_id": request_id,
                            "document_id": document_id,
                            "linked_by": actor,
                            "linked_at": now,
                        }
                        for document_id in dict.fromkeys(document_ids)
                    ]
                )
                .on_conflict_do_nothing()
            )
            await session.commit()
            return result.rowcount or 0

    async def unlink(self, request_id: UUID, document_id: UUID) -> bool:
        """Remove one link; the document itself is not touched here."""

        async with self.database.session_factory() as session:
            result = await session.execute(
                delete(L).where(L.request_id == request_id, L.document_id == document_id)
            )
            await session.commit()
            return bool(result.rowcount)

    async def _attachments(
        self, request_id: UUID, document_id: UUID | None = None
    ) -> list[RequestAttachment]:
        query = (
            select(L, DocumentModel)
            .join(DocumentModel, DocumentModel.id == L.document_id)
            .where(L.request_id == request_id)
            .order_by(L.linked_at.desc(), DocumentModel.name)
        )
        if document_id is not None:
            query = query.where(L.document_id == document_id)
        async with self.database.session_factory() as session:
            rows = await session.execute(query)
            return [
                RequestAttachment(
                    document_id=document.id,
                    name=document.name,
                    original_filename=document.original_filename,
                    extension=document.extension,
                    content_type=document.content_type,
                    size_bytes=document.size_bytes,
                    uploaded_by=document.uploaded_by,
                    uploaded_at=document.created_at,
                    linked_by=link.linked_by,
                    linked_at=link.linked_at,
                )
                for link, document in rows.all()
            ]

    async def list_for_request(self, request_id: UUID) -> list[RequestAttachment]:
        """The documents backing a request, newest first."""

        return await self._attachments(request_id)

    async def get_link(self, request_id: UUID, document_id: UUID) -> RequestAttachment | None:
        """One document of a request, or ``None`` when that request does not have it."""

        found = await self._attachments(request_id, document_id)
        return found[0] if found else None

    async def is_linked(self, document_id: UUID) -> bool:
        """Whether a request or a support still holds the document."""

        async with self.database.session_factory() as session:
            return bool(
                await session.scalar(
                    select(
                        or_(
                            exists().where(L.document_id == document_id),
                            exists().where(S.document_id == document_id),
                        )
                    )
                )
            )


__all__ = ["SqlAlchemyRequestAttachmentRepository"]
