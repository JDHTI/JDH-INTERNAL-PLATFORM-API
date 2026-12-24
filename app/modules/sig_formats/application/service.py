"""Use cases of the SIG formats (module ``formatos``): fill, consult, export and import.

Rules:
- Each format belongs to an area (SST, Ambiental) and the keys count there. A format that is not
  exclusive also opens to an area without formats of its own where ``formatos`` is on.
- ``formatos: read`` sees the formats, their inspections and files, and downloads the original
  sheet, empty or filled with an inspection. ``formatos: manage`` registers inspections and
  attaches files to the ones it registered.
- ``gestion-formatos: manage`` loads the original sheet of a version into the document manager,
  imports historical workbooks, voids inspections and attaches files to any of them.
- An inspection is never edited: what it says is what was registered, with who and when. A
  wrong one is voided with a reason and registered again.
- Every file (original sheet, support, historical workbook) lives in the document manager of
  the format's area, in one folder per format, tagged with the format code.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from app.core.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
)
from app.modules.identity.domain.principal import Principal
from app.modules.sig_formats.domain.definition import Definition, check, subject_of
from app.modules.sig_formats.domain.entities import (
    FILE_ORIGINAL,
    FILE_SUPPORT,
    SOURCE_APP,
    SOURCE_IMPORT,
    Format,
    FormatActivity,
    FormatVersion,
    Inspection,
    InspectionFile,
    InspectionImport,
)
from app.modules.sig_formats.domain.indicator import (
    Indicator,
    IndicatorRow,
    build_indicator,
    weighings,
)
from app.modules.sig_formats.domain.ports import (
    FileLink,
    FileStore,
    FormatRepository,
    InspectionFilters,
    ParsedInspection,
    Permissions,
    SiteDirectory,
    WorkbookCodec,
)

_LOCAL = ZoneInfo("America/Bogota")
_XLSX = (".xlsx", ".xlsm")
_MAX_FILES = 20
_NO_INSPECTOR = "No registrado en el archivo"


@dataclass(frozen=True)
class FormatPermissions:
    can_read: bool
    # Fill inspections (``formatos: manage``).
    can_register: bool
    # Original sheets, history, voids (``gestion-formatos: manage``).
    can_manage: bool


@dataclass(frozen=True)
class Upload:
    filename: str
    content: bytes


@dataclass(frozen=True)
class InspectionInput:
    """What the app sends to register an inspection."""

    inspected_on: date
    header: dict[str, Any]
    sections: dict[str, Any]
    inspector_name: str | None = None
    observations: str | None = None


@dataclass(frozen=True)
class InspectionPage:
    items: list[Inspection]
    total: int
    page: int
    size: int


@dataclass(frozen=True)
class PreviewRow:
    """What one inspection of a workbook would become."""

    sheet: str
    label: str
    inspected_on: date | None
    inspector_name: str | None
    site: str | None
    score: Any
    bad_count: int
    answered: int
    error: str | None


@dataclass(frozen=True)
class ImportPreview:
    rows: list[PreviewRow]
    issues: list[str]
    source_version: str | None
    version: str


@dataclass(frozen=True)
class ImportResult:
    batch: InspectionImport
    inspections: list[Inspection]


@dataclass(frozen=True)
class IndicatorPeriod:
    """What an indicator covers; without dates, the year to date."""

    date_from: date | None = None
    date_to: date | None = None
    site: str | None = None


@dataclass(frozen=True)
class IndicatorReport:
    date_from: date
    date_to: date
    site: str | None
    # The formats it comes from, with how many inspections of each fed it.
    sources: list[tuple[Format, int]]
    indicator: Indicator


def _clean(value: str | None, max_length: int) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split()) if max_length <= 500 else value.strip()
    return text[:max_length] or None


def _union(*held: frozenset[str] | None) -> frozenset[str] | None:
    """Every area when any of them is every area (``None``)."""

    if any(slugs is None for slugs in held):
        return None
    return frozenset().union(*(slugs for slugs in held if slugs))


def _covers(slugs: frozenset[str] | None, fmt: Format, owners: frozenset[str]) -> bool:
    """Whether holding a key in ``slugs`` reaches the format: from its own area or, when it is
    not exclusive, from an area without formats of its own."""

    if slugs is None or fmt.area_slug in slugs:
        return True
    return not fmt.is_exclusive and bool(slugs - owners)


@dataclass(frozen=True)
class _Reach:
    """The areas where the caller reads, registers and manages (``None``: every area)."""

    read: frozenset[str] | None
    register: frozenset[str] | None
    manage: frozenset[str] | None
    # Areas with formats of their own.
    owners: frozenset[str]

    def on(self, fmt: Format) -> FormatPermissions:
        return FormatPermissions(
            can_read=_covers(self.read, fmt, self.owners),
            can_register=_covers(self.register, fmt, self.owners),
            can_manage=_covers(self.manage, fmt, self.owners),
        )


class SigFormatService:
    """Formats of the SIG and their inspections."""

    def __init__(
        self,
        repository: FormatRepository,
        files: FileStore,
        workbooks: WorkbookCodec,
        sites: SiteDirectory,
        registrars: Permissions,
        managers: Permissions,
        max_upload_bytes: int,
        indicator_sheet: Callable[[bytes, Sequence[IndicatorRow]], bytes],
        today: Callable[[], date] | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (FormatRepository): Formats, inspections and imports.
            files (FileStore): The document manager of the formats' area.
            workbooks (WorkbookCodec): The binding to the original Excel sheets.
            sites (SiteDirectory): Sites offered as «sede».
            registrars (Permissions): ``formatos``: ``read`` sees, ``manage`` registers.
            managers (Permissions): ``gestion-formatos``: ``manage`` administers.
            max_upload_bytes (int): Largest file accepted.
            indicator_sheet (Callable): Writes the waste indicator on its original sheet.
            today (Callable[[], date] | None): Today's date in Colombia (tests fix it).
        """

        self.repository = repository
        self.files = files
        self.workbooks = workbooks
        self.site_directory = sites
        self.registrars = registrars
        self.managers = managers
        self.max_upload_bytes = max_upload_bytes
        self.indicator_sheet = indicator_sheet
        self.today = today or (lambda: datetime.now(_LOCAL).date())

    # --- Permissions ---

    async def _reach(self, principal: Principal) -> _Reach:
        moderator = principal.is_moderator
        manage = frozenset() if moderator else await self.managers.area_slugs(principal, "manage")
        register = (
            frozenset() if moderator else await self.registrars.area_slugs(principal, "manage")
        )
        return _Reach(
            read=_union(
                await self.registrars.area_slugs(principal, "read"),
                await self.managers.area_slugs(principal, "read"),
            ),
            register=register,
            manage=manage,
            owners=await self.repository.owner_areas(),
        )

    async def permissions(self, principal: Principal, area: str | None = None) -> FormatPermissions:
        """What the caller may do, in any area or in one.

        Args:
            principal (Principal): The caller.
            area (str | None): Only what the area gives (its space in the menu).

        Returns:
            FormatPermissions: Read, register and manage.
        """

        reach = await self._reach(principal)

        def held(slugs: frozenset[str] | None) -> bool:
            return slugs is None or (area in slugs if area else bool(slugs))

        return FormatPermissions(
            can_read=held(reach.read),
            can_register=held(reach.register),
            can_manage=held(reach.manage),
        )

    async def format_permissions(self, principal: Principal, fmt: Format) -> FormatPermissions:
        """What the caller may do with one format, by the area that owns it.

        Args:
            principal (Principal): The caller.
            fmt (Format): The format.

        Returns:
            FormatPermissions: Read, register and manage.
        """

        return (await self._reach(principal)).on(fmt)

    async def _require_read(self, principal: Principal, fmt: Format | None = None) -> None:
        found = await (
            self.format_permissions(principal, fmt) if fmt else self.permissions(principal)
        )
        if not found.can_read:
            raise ForbiddenError("No tienes permiso para ver los formatos")

    async def _require_register(self, principal: Principal, fmt: Format) -> None:
        if not (await self.format_permissions(principal, fmt)).can_register:
            raise ForbiddenError("No tienes permiso para registrar inspecciones")

    async def _require_manage(self, principal: Principal, fmt: Format) -> None:
        if not (await self.format_permissions(principal, fmt)).can_manage:
            raise ForbiddenError("No tienes permiso para gestionar los formatos")

    # --- Formats ---

    async def _visible(self, principal: Principal, area: str | None = None) -> list[Format]:
        """The active formats the caller sees; with ``area``, those of that area's menu."""

        reach = await self._reach(principal)
        if reach.read is not None and not (area in reach.read if area else reach.read):
            raise ForbiddenError("No tienes permiso para ver los formatos")
        formats = [fmt for fmt in await self.repository.list_formats() if reach.on(fmt).can_read]
        if area is None:
            return formats
        return [fmt for fmt in formats if _covers(frozenset({area}), fmt, reach.owners)]

    async def list_formats(
        self, principal: Principal, area: str | None = None
    ) -> list[tuple[Format, FormatActivity]]:
        """Active formats for the menu, with how much each one is used.

        Args:
            principal (Principal): The caller.
            area (str | None): Only those of this area's menu.

        Returns:
            list[tuple[Format, FormatActivity]]: Ordered by process, category and order.
        """

        formats = await self._visible(principal, area)
        activity = await self.repository.activity()
        return [(fmt, activity.get(fmt.id, FormatActivity())) for fmt in formats]

    async def get_format(self, principal: Principal, slug: str) -> Format:
        """A format with its versions.

        Args:
            principal (Principal): The caller.
            slug (str): Slug or code.

        Returns:
            Format: The format.
        """

        fmt = await self._format(slug)
        await self._require_read(principal, fmt)
        return fmt

    async def _format(self, slug: str) -> Format:
        fmt = await self.repository.get_format(slug)
        if fmt is None or not fmt.is_active:
            raise NotFoundError("Formato no encontrado")
        if fmt.current is None:
            raise NotFoundError("El formato no tiene una versión vigente")
        return fmt

    @staticmethod
    def _version(fmt: Format, version: str | None) -> FormatVersion:
        if version is None:
            return fmt.current  # type: ignore[return-value]
        found = next((item for item in fmt.versions if item.version == version), None)
        if found is None:
            raise NotFoundError(f"El formato {fmt.code} no tiene la versión {version}")
        return found

    async def sites(self, principal: Principal) -> list[str]:
        """Sites offered as «sede».

        Args:
            principal (Principal): The caller.

        Returns:
            list[str]: Active site names.
        """

        await self._require_read(principal)
        return await self.site_directory.names()

    # --- Inspections ---

    async def register(
        self, principal: Principal, slug: str, command: InspectionInput
    ) -> Inspection:
        """Register an inspection filled in the app with the format's current version.

        Args:
            principal (Principal): Who registers; kept with the inspection.
            slug (str): The format.
            command (InspectionInput): Date, header, answers and observations.

        Returns:
            Inspection: The stored inspection with its consecutive.
        """

        fmt = await self._format(slug)
        await self._require_register(principal, fmt)
        version = fmt.current
        assert version is not None
        if version.definition.sources:
            raise InvalidInputError(
                f"El {fmt.code} se calcula con {' y '.join(version.definition.sources)}: "
                "registra el aforo en esos formatos"
            )
        if command.inspected_on > self.today():
            raise InvalidInputError("La fecha de la inspección no puede ser futura")
        answers = check(version.definition, command.header, command.sections)
        inspector = _clean(command.inspector_name, 200) or principal.display_name or principal.email
        inspection = self._new(
            fmt,
            version,
            principal,
            inspected_on=command.inspected_on,
            inspector_name=inspector,
            header=answers.header,
            sections=answers.sections,
            stats=answers.stats,
            observations=_clean(command.observations, 4000),
            source=SOURCE_APP,
        )
        return (await self.repository.add_inspections([inspection]))[0]

    def _new(
        self,
        fmt: Format,
        version: FormatVersion,
        principal: Principal,
        *,
        inspected_on: date,
        inspector_name: str,
        header: dict[str, Any],
        sections: dict[str, Any],
        stats,
        observations: str | None,
        source: str,
        import_id: UUID | None = None,
    ) -> Inspection:
        definition = version.definition
        site_key = definition.site_key
        return Inspection(
            id=uuid4(),
            format_id=fmt.id,
            format_code=fmt.code,
            format_version_id=version.id,
            version=version.version,
            inspected_on=inspected_on,
            inspector_name=inspector_name,
            header=header,
            sections=sections,
            ok_count=stats.ok,
            bad_count=stats.bad,
            na_count=stats.na,
            score=stats.score,
            source=source,
            registered_by_id=principal.user_id,
            registered_by_email=principal.email,
            registered_by_name=principal.display_name,
            registered_at=datetime.now(UTC),
            site=header.get(site_key) if site_key else None,
            subject=subject_of(definition, header),
            observations=observations,
            import_id=import_id,
        )

    async def list_inspections(
        self,
        principal: Principal,
        slug: str | None,
        filters: InspectionFilters,
        page: int = 1,
        size: int = 20,
        area: str | None = None,
    ) -> InspectionPage:
        """A page of inspections, of one format or all.

        Args:
            principal (Principal): The caller.
            slug (str | None): The format; ``None`` lists every format.
            filters (InspectionFilters): Dates, sede, text, source, voided.
            page (int): 1-based page.
            size (int): Page size, at most 100.
            area (str | None): Without a format, only those of this area's menu.

        Returns:
            InspectionPage: The page.
        """

        if slug is not None:
            filters = replace(filters, format_id=(await self.get_format(principal, slug)).id)
        else:
            visible = await self._visible(principal, area)
            filters = replace(filters, format_ids=tuple(fmt.id for fmt in visible))
        page, size = max(page, 1), min(max(size, 1), 100)
        items, total = await self.repository.list_inspections(filters, page, size)
        return InspectionPage(items=items, total=total, page=page, size=size)

    async def get_inspection(
        self, principal: Principal, inspection_id: UUID
    ) -> tuple[Inspection, Format, FormatVersion]:
        """An inspection with the format and version it was filled with.

        Args:
            principal (Principal): The caller.
            inspection_id (UUID): The inspection.

        Returns:
            tuple[Inspection, Format, FormatVersion]: The inspection and its form.
        """

        found = await self._inspection(inspection_id)
        await self._require_read(principal, found[1])
        return found

    async def _inspection(self, inspection_id: UUID) -> tuple[Inspection, Format, FormatVersion]:
        inspection = await self.repository.get_inspection(inspection_id)
        if inspection is None:
            raise NotFoundError("Inspección no encontrada")
        fmt = await self.repository.get_format(inspection.format_code)
        if fmt is None:
            raise NotFoundError("Formato no encontrado")
        version = next(v for v in fmt.versions if v.id == inspection.format_version_id)
        return inspection, fmt, version

    async def void(self, principal: Principal, inspection_id: UUID, reason: str) -> Inspection:
        """Void an inspection with a reason; it stays visible, out of the figures.

        Args:
            principal (Principal): A manager of the formats.
            inspection_id (UUID): The inspection.
            reason (str): Why.

        Returns:
            Inspection: The voided inspection.
        """

        inspection, fmt, _ = await self._inspection(inspection_id)
        await self._require_manage(principal, fmt)
        if inspection.is_void:
            raise ConflictError("La inspección ya está anulada")
        reason = _clean(reason, 500)
        if not reason:
            raise InvalidInputError("Escribe el motivo de la anulación")
        inspection.voided_at = datetime.now(UTC)
        inspection.voided_by = principal.email
        inspection.void_reason = reason
        await self.repository.void_inspection(inspection)
        return inspection

    # --- Files of an inspection ---

    def _check_size(self, upload: Upload) -> None:
        if not upload.content:
            raise InvalidInputError("El archivo está vacío")
        if len(upload.content) > self.max_upload_bytes:
            limit = self.max_upload_bytes // (1024 * 1024)
            raise PayloadTooLargeError(f"El archivo supera el máximo de {limit} MB")

    async def attach(
        self, principal: Principal, inspection_id: UUID, upload: Upload
    ) -> InspectionFile:
        """Attach a support (photo, signed sheet) to an inspection.

        Its registrant or a manager may; never to a voided one.

        Args:
            principal (Principal): The caller.
            inspection_id (UUID): The inspection.
            upload (Upload): The file.

        Returns:
            InspectionFile: The stored file.
        """

        inspection, fmt, _ = await self._inspection(inspection_id)
        permissions = await self.format_permissions(principal, fmt)
        own = permissions.can_register and inspection.registered_by_id == principal.user_id
        if not (own or permissions.can_manage):
            raise ForbiddenError("Solo quien registró la inspección o la gestión de formatos")
        if inspection.is_void:
            raise ConflictError("La inspección está anulada")
        if len(inspection.files) >= _MAX_FILES:
            raise ConflictError(f"Una inspección admite máximo {_MAX_FILES} archivos")
        self._check_size(upload)
        stamp = datetime.now(_LOCAL)
        stem = upload.filename.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        stored = await self.files.store(
            principal,
            fmt,
            upload.filename,
            upload.content,
            name=f"{inspection.consecutive} {stem[:80]} {stamp:%Y%m%d%H%M%S}",
            description=f"Soporte de la inspección {inspection.consecutive}",
            tags=[fmt.code.lower(), "inspección", inspection.consecutive.lower()],
        )
        file = InspectionFile(
            document_id=stored.id,
            name=stored.name,
            kind=FILE_SUPPORT,
            uploaded_by=principal.email,
            created_at=datetime.now(UTC),
        )
        try:
            await self.repository.add_file(inspection.id, file)
        except Exception:
            await self.files.discard(principal, stored.id)
            raise
        return file

    async def detach(self, principal: Principal, inspection_id: UUID, document_id: UUID) -> None:
        """Remove a support of an inspection (managers; the historical workbook stays).

        Args:
            principal (Principal): A manager.
            inspection_id (UUID): The inspection.
            document_id (UUID): The support.

        Returns:
            None
        """

        inspection, fmt, _ = await self._inspection(inspection_id)
        await self._require_manage(principal, fmt)
        file = next((f for f in inspection.files if f.document_id == document_id), None)
        if file is None:
            raise NotFoundError("Archivo no encontrado en la inspección")
        if file.kind != FILE_SUPPORT:
            raise ConflictError("El archivo histórico se conserva con la importación")
        await self.repository.remove_file(inspection.id, document_id)
        await self.files.discard(principal, document_id)

    async def file_link(
        self, principal: Principal, inspection_id: UUID, document_id: UUID, inline: bool
    ) -> FileLink:
        """A temporary link to a file of an inspection.

        Args:
            principal (Principal): The caller.
            inspection_id (UUID): The inspection.
            document_id (UUID): One of its files.
            inline (bool): To display it instead of saving it.

        Returns:
            FileLink: The link.
        """

        inspection, fmt, _ = await self._inspection(inspection_id)
        await self._require_read(principal, fmt)
        if all(f.document_id != document_id for f in inspection.files):
            raise NotFoundError("Archivo no encontrado en la inspección")
        return await self.files.link(principal, document_id, inline=inline)

    # --- The original sheet ---

    async def template(
        self, principal: Principal, slug: str, version: str | None = None
    ) -> tuple[bytes, str]:
        """The original, empty sheet of a version.

        Args:
            principal (Principal): The caller.
            slug (str): The format.
            version (str | None): The version; the current one by default.

        Returns:
            tuple[bytes, str]: The workbook and its file name.
        """

        fmt = await self._format(slug)
        await self._require_read(principal, fmt)
        chosen = self._version(fmt, version)
        return await self._template_bytes(principal, fmt, chosen), self._template_name(fmt, chosen)

    @staticmethod
    def _template_name(fmt: Format, version: FormatVersion) -> str:
        return version.template_filename or f"{fmt.code} {fmt.name} V{version.version}.xlsx"

    async def _template_bytes(
        self, principal: Principal, fmt: Format, version: FormatVersion
    ) -> bytes:
        if version.template_document_id is not None:
            return await self.files.read(principal, version.template_document_id)
        bundled = self.workbooks.bundled_template(fmt.code, version.version)
        if bundled is None:
            raise NotFoundError(
                f"El formato {fmt.code} V{version.version} no tiene cargado su Excel original"
            )
        return bundled

    async def upload_template(
        self, principal: Principal, slug: str, version: str | None, upload: Upload
    ) -> FormatVersion:
        """Keep the original sheet of a version in the document manager.

        It replaces the sheet shipped with the API for exports; the previous document stays in
        the document manager.

        Args:
            principal (Principal): A manager.
            slug (str): The format.
            version (str | None): The version; the current one by default.
            upload (Upload): The ``.xlsx``.

        Returns:
            FormatVersion: The version, pointing at its document.
        """

        fmt = await self._format(slug)
        await self._require_manage(principal, fmt)
        chosen = self._version(fmt, version)
        self._check_xlsx(upload)
        stamp = datetime.now(_LOCAL)
        stored = await self.files.store(
            principal,
            fmt,
            upload.filename,
            upload.content,
            name=f"{fmt.code} V{chosen.version} formato original {stamp:%Y%m%d%H%M%S}",
            description=f"Formato original {fmt.code} {fmt.name}, versión {chosen.version}",
            tags=[fmt.code.lower(), "formato original", f"v{chosen.version}"],
        )
        try:
            await self.repository.set_template(chosen.id, stored.id, upload.filename)
        except Exception:
            await self.files.discard(principal, stored.id)
            raise
        return replace(chosen, template_document_id=stored.id, template_filename=upload.filename)

    def _check_xlsx(self, upload: Upload) -> None:
        if not upload.filename.lower().endswith(_XLSX):
            raise InvalidInputError("El archivo debe ser un Excel .xlsx")
        self._check_size(upload)

    async def export(self, principal: Principal, inspection_id: UUID) -> tuple[bytes, str]:
        """An inspection written on its original sheet, as the SIG prints it.

        Args:
            principal (Principal): The caller.
            inspection_id (UUID): The inspection.

        Returns:
            tuple[bytes, str]: The workbook and its file name.
        """

        inspection, fmt, version = await self._inspection(inspection_id)
        await self._require_read(principal, fmt)
        if not self.workbooks.supports(fmt.code):
            raise NotFoundError(f"El formato {fmt.code} no tiene vínculo con su Excel original")
        template = await self._template_bytes(principal, fmt, version)
        content = self.workbooks.write(fmt.code, version.definition, inspection, template)
        return content, f"{inspection.consecutive} {fmt.short_name} {inspection.inspected_on}.xlsx"

    # --- The waste indicator (P.34.F.03) ---

    async def _indicator(
        self, principal: Principal, slug: str, period: IndicatorPeriod
    ) -> tuple[Format, IndicatorReport]:
        fmt = await self._format(slug)
        await self._require_read(principal, fmt)
        assert fmt.current is not None
        codes = fmt.current.definition.sources
        if not codes:
            raise NotFoundError(f"El formato {fmt.code} no es un indicador")
        today = self.today()
        date_from = period.date_from or date((period.date_to or today).year, 1, 1)
        date_to = period.date_to or max(today, date_from)
        if date_to < date_from:
            raise InvalidInputError("La fecha final es anterior a la inicial")
        sources = [item for item in await self.repository.list_formats() if item.code in codes]
        filters = InspectionFilters(
            format_ids=tuple(item.id for item in sources),
            date_from=date_from,
            date_to=date_to,
            site=period.site,
        )
        inspections = await self.repository.every_inspection(filters)
        found = [
            weighing
            for item in inspections
            for weighing in weighings(item.format_code, item.inspected_on, item.site, item.sections)
        ]
        return fmt, IndicatorReport(
            date_from=date_from,
            date_to=date_to,
            site=period.site,
            sources=[
                (item, sum(1 for each in inspections if each.format_id == item.id))
                for item in sources
            ],
            indicator=build_indicator(found),
        )

    async def indicator(
        self, principal: Principal, slug: str, period: IndicatorPeriod
    ) -> IndicatorReport:
        """The waste indicator of a period, out of the valid weighings registered.

        Args:
            principal (Principal): The caller.
            slug (str): The indicator (``indicador-residuos``).
            period (IndicatorPeriod): Dates (the year to date by default) and sede.

        Returns:
            IndicatorReport: Totals, months, sites, daily rows and what fed them.
        """

        return (await self._indicator(principal, slug, period))[1]

    async def export_indicator(
        self, principal: Principal, slug: str, period: IndicatorPeriod
    ) -> tuple[bytes, str]:
        """The indicator on its original sheet.

        Args:
            principal (Principal): The caller.
            slug (str): The indicator.
            period (IndicatorPeriod): Dates and sede.

        Returns:
            tuple[bytes, str]: The workbook and its file name.
        """

        fmt, report = await self._indicator(principal, slug, period)
        assert fmt.current is not None
        template = await self._template_bytes(principal, fmt, fmt.current)
        content = self.indicator_sheet(template, report.indicator.rows)
        place = f" {report.site}" if report.site else ""
        name = f"{fmt.code} {fmt.short_name}{place} {report.date_from} a {report.date_to}.xlsx"
        return content, name

    # --- Historical workbooks ---

    async def _parse(
        self, fmt: Format, definition: Definition, upload: Upload, fallback: date | None
    ) -> tuple[list[tuple[ParsedInspection, Any, str | None]], list[str], str | None]:
        if not self.workbooks.supports(fmt.code):
            raise InvalidInputError(f"El formato {fmt.code} aún no admite carga de históricos")
        self._check_xlsx(upload)
        parsed = self.workbooks.read(fmt.code, definition, upload.content)
        results = []
        today = self.today()
        for item in parsed.inspections:
            inspected_on = item.inspected_on
            if inspected_on is None and fallback is not None:
                inspected_on = fallback + timedelta(days=item.day_offset)
            error = None
            answers = None
            if inspected_on is None:
                error = "No se pudo leer la fecha: indica una fecha por defecto"
            elif inspected_on > today:
                error = f"La fecha {inspected_on} es futura"
            else:
                try:
                    answers = check(definition, item.header, item.sections, strict=False)
                except InvalidInputError as exc:
                    error = str(exc)
            if (
                answers is not None
                and answers.stats.answered == 0
                and not any(answers.sections.values())
            ):
                error = "No tiene respuestas"
            results.append((replace(item, inspected_on=inspected_on), answers, error))
        if not results:
            raise InvalidInputError(
                "No se encontró ninguna inspección en el archivo: revisa que sea el formato "
                f"{fmt.code}"
            )
        return results, list(parsed.issues), parsed.source_version

    async def preview_import(
        self, principal: Principal, slug: str, upload: Upload, fallback: date | None = None
    ) -> ImportPreview:
        """What a historical workbook holds, without storing anything.

        Args:
            principal (Principal): A manager.
            slug (str): The format.
            upload (Upload): The ``.xlsx``.
            fallback (date | None): Date for the inspections whose date cannot be read; for a
                weekly sheet, the first day of its week.

        Returns:
            ImportPreview: One row per inspection found, with its problems.
        """

        fmt = await self._format(slug)
        await self._require_manage(principal, fmt)
        version = fmt.current
        assert version is not None
        results, issues, source_version = await self._parse(
            fmt, version.definition, upload, fallback
        )
        site_key = version.definition.site_key
        rows = [
            PreviewRow(
                sheet=item.sheet,
                label=item.label,
                inspected_on=item.inspected_on,
                inspector_name=item.inspector_name,
                site=(answers.header.get(site_key) if answers and site_key else None),
                score=answers.stats.score if answers else None,
                bad_count=answers.stats.bad if answers else 0,
                answered=answers.stats.answered if answers else 0,
                error=error,
            )
            for item, answers, error in results
        ]
        return ImportPreview(
            rows=rows, issues=issues, source_version=source_version, version=version.version
        )

    async def run_import(
        self, principal: Principal, slug: str, upload: Upload, fallback: date | None = None
    ) -> ImportResult:
        """Store the inspections of a historical workbook; the file goes to the document manager.

        The inspections that cannot be read are skipped and reported; the same workbook is
        never imported twice into a format.

        Args:
            principal (Principal): A manager; recorded as who imported.
            slug (str): The format.
            upload (Upload): The ``.xlsx``.
            fallback (date | None): Date for the inspections whose date cannot be read; for a
                weekly sheet, the first day of its week.

        Returns:
            ImportResult: The import and the inspections created.
        """

        fmt = await self._format(slug)
        await self._require_manage(principal, fmt)
        version = fmt.current
        assert version is not None
        results, issues, source_version = await self._parse(
            fmt, version.definition, upload, fallback
        )
        valid = [(item, answers) for item, answers, error in results if error is None]
        skipped = [f"{item.label}: {error}" for item, _, error in results if error is not None]
        if not valid:
            raise InvalidInputError(
                "Ninguna inspección del archivo se puede cargar: " + "; ".join(skipped[:5])
            )
        checksum = hashlib.sha256(upload.content).hexdigest()
        if await self.repository.import_exists(fmt.id, checksum):
            raise ConflictError("Este archivo ya se cargó en el formato")
        stamp = datetime.now(_LOCAL)
        stem = upload.filename.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0][:80]
        stored = await self.files.store(
            principal,
            fmt,
            upload.filename,
            upload.content,
            name=f"{fmt.code} histórico {stem} {stamp:%Y%m%d%H%M%S}",
            description=f"Histórico de inspecciones {fmt.code} cargado desde Excel",
            tags=[fmt.code.lower(), "histórico"],
        )
        batch_id = uuid4()
        batch = InspectionImport(
            id=batch_id,
            format_id=fmt.id,
            format_version_id=version.id,
            filename=upload.filename[:255],
            document_id=stored.id,
            imported_by_email=principal.email,
            imported_by_name=principal.display_name,
            created_at=datetime.now(UTC),
            created=len(valid),
            skipped=len(skipped),
            issues=tuple(issues + skipped),
            source_version=source_version,
            checksum=checksum,
        )
        inspections = []
        for item, answers in valid:
            inspection = self._new(
                fmt,
                version,
                principal,
                inspected_on=item.inspected_on,  # type: ignore[arg-type]
                inspector_name=_clean(item.inspector_name, 200) or _NO_INSPECTOR,
                header=answers.header,
                sections=answers.sections,
                stats=answers.stats,
                observations=_clean(item.observations, 4000),
                source=SOURCE_IMPORT,
                import_id=batch_id,
            )
            inspection.files.append(
                InspectionFile(
                    document_id=stored.id,
                    name=stored.name,
                    kind=FILE_ORIGINAL,
                    uploaded_by=principal.email,
                    created_at=batch.created_at,
                )
            )
            inspections.append(inspection)
        try:
            created = await self.repository.add_inspections(inspections, batch=batch)
        except Exception:
            await self.files.discard(principal, stored.id)
            raise
        return ImportResult(batch=batch, inspections=created)

    async def list_imports(self, principal: Principal, slug: str) -> list[InspectionImport]:
        """The latest historical imports of a format.

        Args:
            principal (Principal): A manager.
            slug (str): The format.

        Returns:
            list[InspectionImport]: Newest first.
        """

        fmt = await self._format(slug)
        await self._require_manage(principal, fmt)
        return await self.repository.list_imports(fmt.id)


__all__ = [
    "FormatPermissions",
    "ImportPreview",
    "ImportResult",
    "InspectionInput",
    "InspectionPage",
    "PreviewRow",
    "SigFormatService",
    "Upload",
]
