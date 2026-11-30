"""PostgreSQL implementation of the document repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.documents.domain.entities import Document, DocumentFolder, TagColor
from app.modules.documents.domain.ports import SearchFilters
from app.modules.documents.infrastructure.models import (
    DocumentFolderModel,
    DocumentModel,
    DocumentTagColorModel,
)

_DOCUMENT_IN_USE = "Una ruta de formación usa este documento: quítalo de la ruta antes de borrarlo"

_DOCUMENT_FIELDS = (
    "id",
    "area_id",
    "folder_id",
    "name",
    "original_filename",
    "extension",
    "content_type",
    "size_bytes",
    "checksum_sha256",
    "storage_key",
    "description",
    "tags",
    "uploaded_by",
    "created_at",
    "updated_at",
)


def _folder(m: DocumentFolderModel) -> DocumentFolder:
    return DocumentFolder(
        id=m.id,
        area_id=m.area_id,
        name=m.name,
        description=m.description,
        created_by=m.created_by,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def _document(m: DocumentModel) -> Document:
    return Document(**{name: getattr(m, name) for name in _DOCUMENT_FIELDS})


def _tag_color(m: DocumentTagColorModel) -> TagColor:
    return TagColor(
        area_id=m.area_id,
        tag=m.tag,
        color=m.color,
        updated_by=m.updated_by,
        updated_at=m.updated_at,
    )


class SqlAlchemyDocumentRepository:
    """Persist folders and the document index; each operation owns its transaction."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared engine and session factory.
        """

        self.database = database

    async def _commit(self, session, conflict: str) -> None:
        try:
            await session.commit()
        except IntegrityError as exc:
            raise ConflictError(conflict) from exc

    # --- Folders ---

    async def list_folders(self, area_id: UUID) -> list[tuple[DocumentFolder, int]]:
        """List the folders of an area with their document count.

        Args:
            area_id (UUID): The area.

        Returns:
            list[tuple[DocumentFolder, int]]: Folders ordered by name, each with
                how many documents it holds.
        """

        counts = (
            select(DocumentModel.folder_id, func.count().label("n"))
            .where(DocumentModel.area_id == area_id)
            .group_by(DocumentModel.folder_id)
            .subquery()
        )
        query = (
            select(DocumentFolderModel, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.folder_id == DocumentFolderModel.id)
            .where(DocumentFolderModel.area_id == area_id)
            .order_by(func.lower(DocumentFolderModel.name))
        )
        async with self.database.session_factory() as session:
            result = await session.execute(query)
            return [(_folder(f), int(n)) for f, n in result.all()]

    async def get_folder(self, area_id: UUID, folder_id: UUID) -> DocumentFolder | None:
        """Find a folder inside a given area.

        Args:
            area_id (UUID): Area that must own the folder.
            folder_id (UUID): The folder.

        Returns:
            DocumentFolder | None: The folder when it belongs to the area.
        """

        async with self.database.session_factory() as session:
            result = await session.execute(
                select(DocumentFolderModel).where(
                    DocumentFolderModel.area_id == area_id, DocumentFolderModel.id == folder_id
                )
            )
            model = result.scalar_one_or_none()
            return _folder(model) if model else None

    async def folder_name_taken(
        self, area_id: UUID, name: str, exclude_id: UUID | None = None
    ) -> bool:
        """Check whether the area already has a folder with this name.

        Args:
            area_id (UUID): The area.
            name (str): Name compared case-insensitively.
            exclude_id (UUID | None): Folder to ignore (the one being edited).

        Returns:
            bool: ``True`` when the name is in use.
        """

        condition = (DocumentFolderModel.area_id == area_id) & (
            func.lower(DocumentFolderModel.name) == name.lower()
        )
        if exclude_id is not None:
            condition = condition & (DocumentFolderModel.id != exclude_id)
        async with self.database.session_factory() as session:
            return bool((await session.execute(select(exists().where(condition)))).scalar())

    async def create_folder(
        self, area_id: UUID, name: str, description: str | None, created_by: str
    ) -> DocumentFolder:
        """Persist a folder.

        Args:
            area_id (UUID): Owning area.
            name (str): Folder name, unique inside the area.
            description (str | None): Optional description.
            created_by (str): Email of the creator.

        Returns:
            DocumentFolder: The stored folder.
        """

        model = DocumentFolderModel(
            area_id=area_id, name=name, description=description, created_by=created_by
        )
        async with self.database.session_factory() as session:
            session.add(model)
            await self._commit(session, "Ya existe una carpeta con ese nombre en el área")
            await session.refresh(model)
            return _folder(model)

    async def save_folder(self, folder: DocumentFolder) -> DocumentFolder:
        """Persist changes to a folder.

        Args:
            folder (DocumentFolder): Folder with updated fields.

        Returns:
            DocumentFolder: The stored folder.
        """

        async with self.database.session_factory() as session:
            model = await session.get(DocumentFolderModel, folder.id)
            model.name = folder.name
            model.description = folder.description
            await self._commit(session, "Ya existe una carpeta con ese nombre en el área")
            await session.refresh(model)
            return _folder(model)

    async def delete_folder(self, folder_id: UUID) -> None:
        """Delete a folder.

        Args:
            folder_id (UUID): Folder to delete; fails with a conflict while it
                still holds documents.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            await session.execute(
                delete(DocumentFolderModel).where(DocumentFolderModel.id == folder_id)
            )
            await self._commit(session, "La carpeta tiene documentos")

    async def count_folder_documents(self, folder_id: UUID) -> int:
        """Count the documents inside a folder.

        Args:
            folder_id (UUID): The folder.

        Returns:
            int: Number of documents.
        """

        async with self.database.session_factory() as session:
            result = await session.execute(
                select(func.count())
                .select_from(DocumentModel)
                .where(DocumentModel.folder_id == folder_id)
            )
            return int(result.scalar() or 0)

    # --- Documents ---

    async def get_document(self, document_id: UUID) -> Document | None:
        """Find a document by identifier.

        Args:
            document_id (UUID): The document.

        Returns:
            Document | None: The document when it exists.
        """

        async with self.database.session_factory() as session:
            model = await session.get(DocumentModel, document_id)
            return _document(model) if model else None

    async def document_name_taken(
        self, folder_id: UUID, name: str, exclude_id: UUID | None = None
    ) -> bool:
        """Check whether the folder already has a document with this name.

        Args:
            folder_id (UUID): The folder.
            name (str): Name compared case-insensitively.
            exclude_id (UUID | None): Document to ignore (the one being edited).

        Returns:
            bool: ``True`` when the name is in use.
        """

        condition = (DocumentModel.folder_id == folder_id) & (
            func.lower(DocumentModel.name) == name.lower()
        )
        if exclude_id is not None:
            condition = condition & (DocumentModel.id != exclude_id)
        async with self.database.session_factory() as session:
            return bool((await session.execute(select(exists().where(condition)))).scalar())

    async def add_document(self, document: Document) -> Document:
        """Persist a new document index entry.

        Args:
            document (Document): Entry with its identifier already assigned
                (the storage key is derived from it).

        Returns:
            Document: The stored entry.
        """

        values = {n: getattr(document, n) for n in _DOCUMENT_FIELDS}
        values.pop("created_at")
        values.pop("updated_at")
        model = DocumentModel(**values)
        async with self.database.session_factory() as session:
            session.add(model)
            await self._commit(session, "Ya existe un documento con ese nombre en la carpeta")
            await session.refresh(model)
            return _document(model)

    async def save_document(self, document: Document) -> Document:
        """Persist metadata changes of a document.

        Args:
            document (Document): Entry with updated name, description or tags.

        Returns:
            Document: The stored entry.
        """

        async with self.database.session_factory() as session:
            model = await session.get(DocumentModel, document.id)
            model.name = document.name
            model.description = document.description
            model.tags = list(document.tags)
            await self._commit(session, "Ya existe un documento con ese nombre en la carpeta")
            await session.refresh(model)
            return _document(model)

    async def document_in_use(self, document_id: UUID) -> bool:
        """Whether another module holds the document and forbids deleting it.

        It tries the delete and always rolls it back. The other modules' foreign keys
        decide, so this module does not have to know their tables. A training step
        uses ``RESTRICT``, the rest ``SET NULL`` or ``CASCADE``.

        Args:
            document_id (UUID): The document.

        Returns:
            bool: ``True`` when deleting the entry would be refused.
        """

        async with self.database.session_factory() as session:
            try:
                await session.execute(delete(DocumentModel).where(DocumentModel.id == document_id))
            except IntegrityError:
                return True
            finally:
                await session.rollback()
            return False

    async def delete_document(self, document_id: UUID) -> None:
        """Delete a document index entry.

        Args:
            document_id (UUID): The document.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            try:
                await session.execute(delete(DocumentModel).where(DocumentModel.id == document_id))
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError(_DOCUMENT_IN_USE) from exc

    async def search(
        self, filters: SearchFilters, page: int, size: int
    ) -> tuple[list[Document], int]:
        """Search documents, newest first.

        Args:
            filters (SearchFilters): Criteria; tags must all match.
            page (int): 1-based page number.
            size (int): Page size.

        Returns:
            tuple[list[Document], int]: The page of documents and the total count.
        """

        query = select(DocumentModel)
        if filters.area_ids is not None:
            if not filters.area_ids:
                return [], 0
            query = query.where(DocumentModel.area_id.in_(list(filters.area_ids)))
        if filters.folder_id is not None:
            query = query.where(DocumentModel.folder_id == filters.folder_id)
        if filters.text:
            pattern = f"%{filters.text}%"
            query = query.where(
                or_(
                    DocumentModel.name.ilike(pattern),
                    DocumentModel.original_filename.ilike(pattern),
                    DocumentModel.description.ilike(pattern),
                )
            )
        if filters.tags:
            # Every requested tag (AND); served by the GIN index.
            query = query.where(DocumentModel.tags.contains(list(filters.tags)))
        if filters.extension:
            query = query.where(DocumentModel.extension == filters.extension)

        async with self.database.session_factory() as session:
            total = (
                await session.execute(select(func.count()).select_from(query.subquery()))
            ).scalar() or 0
            result = await session.execute(
                query.order_by(DocumentModel.created_at.desc(), DocumentModel.id)
                .offset((page - 1) * size)
                .limit(size)
            )
            return [_document(m) for m in result.scalars()], int(total)

    # --- Tag colors ---

    async def list_tag_colors(self, area_id: UUID) -> list[TagColor]:
        """List the tag colors of an area.

        Args:
            area_id (UUID): The area.

        Returns:
            list[TagColor]: Colors ordered by tag.
        """

        async with self.database.session_factory() as session:
            result = await session.execute(
                select(DocumentTagColorModel)
                .where(DocumentTagColorModel.area_id == area_id)
                .order_by(DocumentTagColorModel.tag)
            )
            return [_tag_color(m) for m in result.scalars()]

    async def save_tag_color(
        self, area_id: UUID, tag: str, color: str, updated_by: str
    ) -> TagColor:
        """Create or replace the color of a tag.

        Args:
            area_id (UUID): The area.
            tag (str): Normalized tag.
            color (str): Normalized ``#rrggbb`` color.
            updated_by (str): Email of whoever set it.

        Returns:
            TagColor: The stored color.
        """

        # Upsert in one statement: two people coloring the same tag at once
        # both succeed and the last write wins, instead of one getting a 409.
        statement = (
            insert(DocumentTagColorModel)
            .values(area_id=area_id, tag=tag, color=color, updated_by=updated_by)
            .on_conflict_do_update(
                index_elements=["area_id", "tag"],
                set_={"color": color, "updated_by": updated_by, "updated_at": func.now()},
            )
            .returning(DocumentTagColorModel)
        )
        async with self.database.session_factory() as session:
            model = (await session.execute(statement)).scalar_one()
            await session.commit()
            return _tag_color(model)

    async def delete_tag_color(self, area_id: UUID, tag: str) -> None:
        """Remove the color of a tag; succeeds when it had none.

        Args:
            area_id (UUID): The area.
            tag (str): Normalized tag.

        Returns:
            None
        """

        async with self.database.session_factory() as session:
            await session.execute(
                delete(DocumentTagColorModel).where(
                    DocumentTagColorModel.area_id == area_id, DocumentTagColorModel.tag == tag
                )
            )
            await session.commit()
