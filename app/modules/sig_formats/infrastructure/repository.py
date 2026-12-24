"""PostgreSQL repository of the SIG formats, their inspections, files and imports."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, String, and_, cast, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFoundError
from app.infrastructure.database import Database
from app.modules.sig_formats.domain.definition import parse_definition
from app.modules.sig_formats.domain.entities import (
    Format,
    FormatActivity,
    FormatVersion,
    Inspection,
    InspectionFile,
    InspectionImport,
)
from app.modules.sig_formats.domain.ports import InspectionFilters
from app.modules.sig_formats.infrastructure.models import (
    SigFormatModel,
    SigFormatVersionModel,
    SigInspectionFileModel,
    SigInspectionImportModel,
    SigInspectionModel,
)


def _version(model: SigFormatVersionModel) -> FormatVersion:
    return FormatVersion(
        id=model.id,
        format_id=model.format_id,
        version=model.version,
        issued_on=model.issued_on,
        definition=parse_definition(model.definition),
        is_current=model.is_current,
        template_document_id=model.template_document_id,
        template_filename=model.template_filename,
        created_at=model.created_at,
    )


def _format(model: SigFormatModel, versions: Sequence[SigFormatVersionModel]) -> Format:
    parsed = tuple(_version(item) for item in sorted(versions, key=lambda v: v.issued_on))
    return Format(
        id=model.id,
        code=model.code,
        slug=model.slug,
        name=model.name,
        short_name=model.short_name,
        process_code=model.process_code,
        process_name=model.process_name,
        category=model.category,
        category_label=model.category_label,
        description=model.description,
        icon=model.icon,
        sort_order=model.sort_order,
        is_active=model.is_active,
        area_slug=model.area_slug,
        is_exclusive=model.is_exclusive,
        current=next((item for item in parsed if item.is_current), None),
        versions=parsed,
    )


def _file(model: SigInspectionFileModel) -> InspectionFile:
    return InspectionFile(
        document_id=model.document_id,
        name=model.name,
        kind=model.kind,
        uploaded_by=model.uploaded_by,
        created_at=model.created_at,
    )


def _inspection(
    model: SigInspectionModel, files: Sequence[SigInspectionFileModel] = ()
) -> Inspection:
    return Inspection(
        id=model.id,
        format_id=model.format_id,
        format_code=model.format_code,
        format_version_id=model.format_version_id,
        version=model.version,
        inspected_on=model.inspected_on,
        inspector_name=model.inspector_name,
        header=dict(model.header or {}),
        sections=dict(model.answers or {}),
        ok_count=model.ok_count,
        bad_count=model.bad_count,
        na_count=model.na_count,
        score=model.score,
        source=model.source,
        registered_by_id=model.registered_by_id,
        registered_by_email=model.registered_by_email,
        registered_by_name=model.registered_by_name,
        registered_at=model.registered_at,
        site=model.site,
        subject=model.subject,
        observations=model.observations,
        import_id=model.import_id,
        number=model.number,
        voided_at=model.voided_at,
        voided_by=model.voided_by,
        void_reason=model.void_reason,
        files=[_file(item) for item in sorted(files, key=lambda f: f.created_at)],
    )


def _import(model: SigInspectionImportModel) -> InspectionImport:
    return InspectionImport(
        id=model.id,
        format_id=model.format_id,
        format_version_id=model.format_version_id,
        filename=model.filename,
        document_id=model.document_id,
        imported_by_email=model.imported_by_email,
        imported_by_name=model.imported_by_name,
        created_at=model.created_at,
        created=model.created_count,
        skipped=model.skipped_count,
        issues=tuple(model.issues or ()),
        source_version=model.source_version,
        checksum=model.checksum,
    )


class SqlAlchemySigFormatRepository:
    """The formats and inspections on PostgreSQL."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared database resource.
        """

        self.database = database

    async def list_formats(self, include_inactive: bool = False) -> list[Format]:
        statement = select(SigFormatModel).order_by(
            SigFormatModel.process_code, SigFormatModel.category, SigFormatModel.sort_order
        )
        if not include_inactive:
            statement = statement.where(SigFormatModel.is_active.is_(True))
        async with self.database.session_factory() as session:
            formats = (await session.scalars(statement)).all()
            versions = (
                await session.scalars(
                    select(SigFormatVersionModel).where(
                        SigFormatVersionModel.format_id.in_([item.id for item in formats])
                    )
                )
            ).all()
        by_format: dict[UUID, list[SigFormatVersionModel]] = {}
        for version in versions:
            by_format.setdefault(version.format_id, []).append(version)
        return [_format(item, by_format.get(item.id, [])) for item in formats]

    async def get_format(self, slug_or_code: str) -> Format | None:
        key = slug_or_code.strip()
        async with self.database.session_factory() as session:
            model = await session.scalar(
                select(SigFormatModel).where(
                    or_(
                        func.lower(SigFormatModel.slug) == key.lower(),
                        func.upper(SigFormatModel.code) == key.upper(),
                    )
                )
            )
            if model is None:
                return None
            versions = (
                await session.scalars(
                    select(SigFormatVersionModel).where(SigFormatVersionModel.format_id == model.id)
                )
            ).all()
        return _format(model, versions)

    async def owner_areas(self) -> frozenset[str]:
        async with self.database.session_factory() as session:
            slugs = await session.scalars(select(SigFormatModel.area_slug).distinct())
            return frozenset(slugs.all())

    async def activity(self) -> dict[UUID, FormatActivity]:
        statement = (
            select(
                SigInspectionModel.format_id,
                func.count(),
                func.max(SigInspectionModel.inspected_on),
            )
            .where(SigInspectionModel.voided_at.is_(None))
            .group_by(SigInspectionModel.format_id)
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return {
            row[0]: FormatActivity(inspections=row[1], last_inspected_on=row[2]) for row in rows
        }

    async def set_template(self, version_id: UUID, document_id: UUID, filename: str) -> None:
        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(
                update(SigFormatVersionModel)
                .where(SigFormatVersionModel.id == version_id)
                .values(template_document_id=document_id, template_filename=filename[:255])
            )
            if result.rowcount == 0:
                raise NotFoundError("La versión del formato ya no existe")

    async def add_inspections(
        self, inspections: Sequence[Inspection], batch: InspectionImport | None = None
    ) -> list[Inspection]:
        async with self.database.session_factory() as session:
            try:
                async with session.begin():
                    if batch is not None:
                        session.add(
                            SigInspectionImportModel(
                                id=batch.id,
                                format_id=batch.format_id,
                                format_version_id=batch.format_version_id,
                                filename=batch.filename,
                                document_id=batch.document_id,
                                checksum=batch.checksum or "",
                                source_version=batch.source_version,
                                created_count=batch.created,
                                skipped_count=batch.skipped,
                                issues=list(batch.issues),
                                imported_by_email=batch.imported_by_email,
                                imported_by_name=batch.imported_by_name,
                                created_at=batch.created_at,
                            )
                        )
                        await session.flush()
                    next_numbers: dict[UUID, int] = {}
                    for format_id in sorted({item.format_id for item in inspections}, key=str):
                        # The format row is the lock that keeps the numbers consecutive.
                        await session.execute(
                            select(SigFormatModel.id)
                            .where(SigFormatModel.id == format_id)
                            .with_for_update()
                        )
                        last = await session.scalar(
                            select(func.coalesce(func.max(SigInspectionModel.number), 0)).where(
                                SigInspectionModel.format_id == format_id
                            )
                        )
                        next_numbers[format_id] = int(last or 0)
                    for item in sorted(
                        inspections, key=lambda i: (i.inspected_on, i.registered_at)
                    ):
                        next_numbers[item.format_id] += 1
                        item.number = next_numbers[item.format_id]
                        session.add(self._model(item))
                    await session.flush()
                    for item in inspections:
                        for file in item.files:
                            session.add(
                                SigInspectionFileModel(
                                    inspection_id=item.id,
                                    document_id=file.document_id,
                                    name=file.name,
                                    kind=file.kind,
                                    uploaded_by=file.uploaded_by,
                                    created_at=file.created_at,
                                )
                            )
            except IntegrityError as exc:
                raise ConflictError(
                    "No se pudo guardar: otra persona registró al mismo tiempo o el archivo ya "
                    "se cargó; inténtalo de nuevo"
                ) from exc
        return list(inspections)

    @staticmethod
    def _model(item: Inspection) -> SigInspectionModel:
        return SigInspectionModel(
            id=item.id,
            format_id=item.format_id,
            format_version_id=item.format_version_id,
            format_code=item.format_code,
            version=item.version,
            number=item.number,
            inspected_on=item.inspected_on,
            site=item.site,
            subject=item.subject,
            inspector_name=item.inspector_name,
            observations=item.observations,
            header=item.header,
            answers=item.sections,
            ok_count=item.ok_count,
            bad_count=item.bad_count,
            na_count=item.na_count,
            score=item.score,
            source=item.source,
            import_id=item.import_id,
            registered_by_id=item.registered_by_id,
            registered_by_email=item.registered_by_email,
            registered_by_name=item.registered_by_name,
            registered_at=item.registered_at,
        )

    async def get_inspection(self, inspection_id: UUID) -> Inspection | None:
        async with self.database.session_factory() as session:
            model = await session.get(SigInspectionModel, inspection_id)
            if model is None:
                return None
            files = (
                await session.scalars(
                    select(SigInspectionFileModel).where(
                        SigInspectionFileModel.inspection_id == inspection_id
                    )
                )
            ).all()
        return _inspection(model, files)

    @staticmethod
    def _filtered(statement: Select, filters: InspectionFilters) -> Select:
        conditions = []
        if filters.format_id is not None:
            conditions.append(SigInspectionModel.format_id == filters.format_id)
        if filters.format_ids is not None:
            conditions.append(SigInspectionModel.format_id.in_(filters.format_ids))
        if filters.date_from is not None:
            conditions.append(SigInspectionModel.inspected_on >= filters.date_from)
        if filters.date_to is not None:
            conditions.append(SigInspectionModel.inspected_on <= filters.date_to)
        if filters.site:
            conditions.append(func.lower(SigInspectionModel.site) == filters.site.strip().lower())
        if filters.source:
            conditions.append(SigInspectionModel.source == filters.source)
        if not filters.include_void:
            conditions.append(SigInspectionModel.voided_at.is_(None))
        if filters.only_with_findings:
            conditions.append(SigInspectionModel.bad_count > 0)
        if filters.text:
            pattern = f"%{filters.text.strip()}%"
            conditions.append(
                or_(
                    SigInspectionModel.subject.ilike(pattern),
                    SigInspectionModel.inspector_name.ilike(pattern),
                    SigInspectionModel.site.ilike(pattern),
                    SigInspectionModel.observations.ilike(pattern),
                    SigInspectionModel.registered_by_email.ilike(pattern),
                    SigInspectionModel.registered_by_name.ilike(pattern),
                    (
                        SigInspectionModel.format_code
                        + "-"
                        + func.lpad(cast(SigInspectionModel.number, String), 5, "0")
                    ).ilike(pattern),
                )
            )
        return statement.where(and_(*conditions)) if conditions else statement

    async def list_inspections(
        self, filters: InspectionFilters, page: int, size: int
    ) -> tuple[list[Inspection], int]:
        base = self._filtered(select(SigInspectionModel), filters)
        count = self._filtered(select(func.count()).select_from(SigInspectionModel), filters)
        async with self.database.session_factory() as session:
            total = int(await session.scalar(count) or 0)
            models = (
                await session.scalars(
                    base.order_by(
                        SigInspectionModel.inspected_on.desc(),
                        SigInspectionModel.registered_at.desc(),
                    )
                    .offset((page - 1) * size)
                    .limit(size)
                )
            ).all()
            files = (
                await session.scalars(
                    select(SigInspectionFileModel).where(
                        SigInspectionFileModel.inspection_id.in_([m.id for m in models])
                    )
                )
            ).all()
        by_inspection: dict[UUID, list[SigInspectionFileModel]] = {}
        for file in files:
            by_inspection.setdefault(file.inspection_id, []).append(file)
        return [_inspection(m, by_inspection.get(m.id, [])) for m in models], total

    async def every_inspection(self, filters: InspectionFilters) -> list[Inspection]:
        statement = self._filtered(select(SigInspectionModel), filters).order_by(
            SigInspectionModel.inspected_on, SigInspectionModel.number
        )
        async with self.database.session_factory() as session:
            return [_inspection(model) for model in (await session.scalars(statement)).all()]

    async def void_inspection(self, inspection: Inspection) -> None:
        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(
                update(SigInspectionModel)
                .where(
                    SigInspectionModel.id == inspection.id, SigInspectionModel.voided_at.is_(None)
                )
                .values(
                    voided_at=inspection.voided_at,
                    voided_by=inspection.voided_by,
                    void_reason=inspection.void_reason,
                )
            )
            if result.rowcount == 0:
                raise ConflictError("La inspección ya está anulada")

    async def add_file(self, inspection_id: UUID, file: InspectionFile) -> None:
        async with self.database.session_factory() as session, session.begin():
            session.add(
                SigInspectionFileModel(
                    inspection_id=inspection_id,
                    document_id=file.document_id,
                    name=file.name,
                    kind=file.kind,
                    uploaded_by=file.uploaded_by,
                    created_at=file.created_at,
                )
            )

    async def remove_file(self, inspection_id: UUID, document_id: UUID) -> None:
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                delete(SigInspectionFileModel).where(
                    SigInspectionFileModel.inspection_id == inspection_id,
                    SigInspectionFileModel.document_id == document_id,
                )
            )

    async def import_exists(self, format_id: UUID, checksum: str) -> bool:
        async with self.database.session_factory() as session:
            found = await session.scalar(
                select(SigInspectionImportModel.id).where(
                    SigInspectionImportModel.format_id == format_id,
                    SigInspectionImportModel.checksum == checksum,
                )
            )
        return found is not None

    async def list_imports(self, format_id: UUID, limit: int = 50) -> list[InspectionImport]:
        async with self.database.session_factory() as session:
            models = (
                await session.scalars(
                    select(SigInspectionImportModel)
                    .where(SigInspectionImportModel.format_id == format_id)
                    .order_by(SigInspectionImportModel.created_at.desc())
                    .limit(limit)
                )
            ).all()
        return [_import(model) for model in models]


__all__ = ["SqlAlchemySigFormatRepository"]
