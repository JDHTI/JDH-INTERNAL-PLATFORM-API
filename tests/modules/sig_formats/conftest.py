"""Fakes of the SIG formats: formats from the shipped definitions, inspections in memory."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.areas.infrastructure.policies import PermissionPolicy
from app.modules.identity.domain.principal import Principal
from app.modules.sig_formats.application.service import SigFormatService
from app.modules.sig_formats.domain.definition import check, parse_definition
from app.modules.sig_formats.domain.entities import (
    Format,
    FormatActivity,
    FormatVersion,
    Inspection,
)
from app.modules.sig_formats.domain.ports import FileLink, StoredFile
from app.modules.sig_formats.infrastructure.bindings import ALL_BINDINGS
from app.modules.sig_formats.infrastructure.indicator_workbook import write_indicator
from app.modules.sig_formats.infrastructure.workbook import OpenpyxlWorkbookCodec
from tests.modules.sig_formats.samples import sample

DEFINITIONS = (
    Path(__file__).resolve().parents[3] / "app" / "modules" / "sig_formats" / "definitions"
)
TODAY = date(2026, 12, 10)
# Ambiental's, as migration 0139 seeds them.
ENVIRONMENTAL_FORMATS: tuple[tuple[str, str, str, str], ...] = (
    ("P.26.F.09", "inspeccion-ambiental", "Inspección ambiental", "01"),
    ("P.31.F.01", "cloro-residual", "Cloro residual", "01"),
    ("P.32.F.01", "limpieza-desinfeccion", "Limpieza general", "02"),
    ("P.32.F.02", "estado-banos", "Estado de baños", "02"),
    ("P.33.F.01", "control-plagas", "Control de plagas", "02"),
    ("P.34.F.01", "residuos-no-peligrosos", "Residuos no peligrosos", "02"),
    ("P.34.F.02", "residuos-peligrosos", "Residuos peligrosos", "02"),
    ("P.35.F.02", "estibas-canastillas", "Estibas y canastillas", "02"),
    ("P.34.F.03", "indicador-residuos", "Indicador de residuos", "01"),
)
# Code, slug, short name, version: as the migration seeds them.
FORMATS = (
    ("P.26.F.01", "extintores", "Extintores", "03"),
    ("P.26.F.02", "botiquin-camilla", "Botiquín y camilla", "02"),
    ("P.26.F.03", "epp", "EPP", "03"),
    ("P.26.F.04", "instalaciones-equipos", "Instalaciones y equipos", "02"),
    ("P.26.F.05", "preoperacional-montacargas", "Preoperacional montacargas", "3"),
    ("P.26.F.06", "seguridad-general", "Seguridad general", "02"),
    ("P.26.F.07", "techos-estructura", "Techos y estructura", "02"),
)

SST_LEADER = "lider.sst@jdh.com.co"
INSPECTOR = "inspector.sst@jdh.com.co"
OPERATOR = "operador.logistica@jdh.com.co"
READER = "auditor@jdh.com.co"
OUTSIDER = "comercial@jdh.com.co"
ENVIRONMENTAL_LEADER = "lider.ambiental@jdh.com.co"
ENVIRONMENTAL_INSPECTOR = "inspector.ambiental@jdh.com.co"
# Where each person holds their grants.
AREA_OF = {OPERATOR: "logistica", ENVIRONMENTAL_LEADER: "ambiental"}
AREA_OF[ENVIRONMENTAL_INSPECTOR] = "ambiental"


def person(email: str, admin: bool = False, role: str = "user") -> Principal:
    return Principal(
        user_id=UUID(int=abs(hash(email)) % (1 << 120)),
        email=email,
        display_name=email.split("@")[0].replace(".", " ").title(),
        is_platform_admin=admin,
        role=role,
    )


def load_definition(code: str, version: str):
    raw = json.loads((DEFINITIONS / f"{code}_v{version}.json").read_text(encoding="utf-8"))
    return parse_definition(raw)


def build_formats() -> list[Format]:
    formats = []
    seeded = [(*row, "sst") for row in FORMATS]
    seeded += [(*row, "ambiental") for row in ENVIRONMENTAL_FORMATS]
    for order, (code, slug, short_name, version, area) in enumerate(seeded, start=1):
        definition = load_definition(code, version)
        format_id = uuid4()
        current = FormatVersion(
            id=uuid4(),
            format_id=format_id,
            version=version,
            issued_on=definition.issued_on,
            definition=definition,
            is_current=True,
        )
        formats.append(
            Format(
                id=format_id,
                code=code,
                slug=slug,
                name=definition.title,
                short_name=short_name,
                process_code="P.26",
                process_name="Gestión de inspecciones",
                category="inspecciones",
                category_label="Inspecciones",
                description=definition.instructions,
                icon=None,
                sort_order=order,
                is_active=True,
                area_slug=area,
                is_exclusive=area != "sst",
                current=current,
                versions=(current,),
            )
        )
    return formats


# A Wednesday: P.26.F.05 writes it in its column of the week.
INSPECTED_ON = date(2026, 12, 9)


def build_inspection(code: str, version: str, inspected_on: date = INSPECTED_ON) -> Inspection:
    definition = load_definition(code, version)
    header, sections = sample(definition)
    checked = check(definition, header, sections)
    return Inspection(
        id=uuid4(),
        format_id=uuid4(),
        format_code=code,
        format_version_id=uuid4(),
        version=version,
        inspected_on=inspected_on,
        inspector_name="Ana Gómez",
        header=checked.header,
        sections=checked.sections,
        ok_count=checked.stats.ok,
        bad_count=checked.stats.bad,
        na_count=checked.stats.na,
        score=checked.stats.score,
        source="app",
        registered_by_id=uuid4(),
        registered_by_email="ana@jdh.com.co",
        registered_by_name="Ana Gómez",
        registered_at=datetime.now(UTC),
        observations=None,
        number=7,
    )


class FakeRepository:
    def __init__(self) -> None:
        self.formats = {fmt.id: fmt for fmt in build_formats()}
        self.inspections: dict = {}
        self.imports: list = []

    async def list_formats(self, include_inactive=False):
        return sorted(self.formats.values(), key=lambda f: f.sort_order)

    async def get_format(self, slug_or_code):
        key = slug_or_code.lower()
        return next((f for f in self.formats.values() if key in (f.slug, f.code.lower())), None)

    async def owner_areas(self):
        return frozenset(fmt.area_slug for fmt in self.formats.values())

    async def activity(self):
        found: dict = {}
        for item in self.inspections.values():
            if item.is_void:
                continue
            before = found.get(item.format_id, FormatActivity())
            last = max(filter(None, [before.last_inspected_on, item.inspected_on]))
            found[item.format_id] = FormatActivity(before.inspections + 1, last)
        return found

    async def set_template(self, version_id, document_id, filename):
        for fmt in list(self.formats.values()):
            versions = tuple(
                replace(v, template_document_id=document_id, template_filename=filename)
                if v.id == version_id
                else v
                for v in fmt.versions
            )
            current = next(v for v in versions if v.is_current)
            self.formats[fmt.id] = replace(fmt, versions=versions, current=current)

    async def add_inspections(self, inspections, batch=None):
        if batch is not None:
            if any(i.checksum == batch.checksum for i in self.imports):
                raise ConflictError("Este archivo ya se cargó en el formato")
            self.imports.append(batch)
        for item in sorted(inspections, key=lambda i: (i.inspected_on, i.registered_at)):
            item.number = 1 + max(
                (i.number for i in self.inspections.values() if i.format_id == item.format_id),
                default=0,
            )
            self.inspections[item.id] = item
        return list(inspections)

    async def get_inspection(self, inspection_id):
        return self.inspections.get(inspection_id)

    async def list_inspections(self, filters, page, size):
        items = [
            i
            for i in self.inspections.values()
            if (filters.format_id is None or i.format_id == filters.format_id)
            and (filters.format_ids is None or i.format_id in filters.format_ids)
            and (filters.include_void or not i.is_void)
            and (filters.site is None or (i.site or "").lower() == filters.site.lower())
            and (not filters.only_with_findings or i.bad_count > 0)
            and (filters.source is None or i.source == filters.source)
        ]
        items.sort(key=lambda i: (i.inspected_on, i.registered_at), reverse=True)
        return items[(page - 1) * size : page * size], len(items)

    async def every_inspection(self, filters):
        found, _ = await self.list_inspections(filters, 1, 10_000)
        return [
            i
            for i in reversed(found)
            if (filters.date_from is None or i.inspected_on >= filters.date_from)
            and (filters.date_to is None or i.inspected_on <= filters.date_to)
        ]

    async def void_inspection(self, inspection):
        self.inspections[inspection.id] = inspection

    async def add_file(self, inspection_id, file):
        self.inspections[inspection_id].files.append(file)

    async def remove_file(self, inspection_id, document_id):
        item = self.inspections[inspection_id]
        item.files = [f for f in item.files if f.document_id != document_id]

    async def import_exists(self, format_id, checksum):
        return any(i.format_id == format_id and i.checksum == checksum for i in self.imports)

    async def list_imports(self, format_id, limit=50):
        return [i for i in reversed(self.imports) if i.format_id == format_id][:limit]


class FakeFiles:
    """The document manager: files by id, with the folder (format code) they went to."""

    def __init__(self) -> None:
        self.stored: dict[UUID, tuple[str, str, bytes, list[str]]] = {}
        self.discarded: list[UUID] = []

    async def store(self, principal, fmt, filename, content, *, name, description, tags):
        document_id = uuid4()
        self.stored[document_id] = (fmt.code, name, content, list(tags))
        return StoredFile(id=document_id, name=name)

    async def read(self, principal, document_id):
        if document_id not in self.stored:
            raise NotFoundError("Documento no encontrado")
        return self.stored[document_id][2]

    async def link(self, principal, document_id, *, inline):
        return FileLink(url=f"https://s3.local/{document_id}", filename="f", expires_in=300)

    async def discard(self, principal, document_id):
        self.stored.pop(document_id, None)
        self.discarded.append(document_id)


class FakeSites:
    async def names(self):
        return ["Bogotá", "Medellín"]


class FakeAreas:
    """``allows`` of the area service from fixed grants: email -> module -> action."""

    def __init__(self, grants: dict[str, dict[str, str]]) -> None:
        self.grants = grants

    async def allows(self, principal, area_slug, module, action="read") -> bool:
        if principal.is_platform_admin:
            return True
        if principal.is_moderator and action == "read":
            return True
        held = self.grants.get(principal.email, {}).get(module)
        return held == "manage" or (held == "read" and action == "read")

    async def module_configs(self, principal, module, action="read"):
        if principal.is_platform_admin or (principal.is_moderator and action == "read"):
            return None
        if not await self.allows(principal, None, module, action):
            return {}
        return {AREA_OF.get(principal.email, "sst"): {}}

    async def require_permission(self, principal, area_slug, module, action="read") -> None:
        if not await self.allows(principal, area_slug, module, action):
            raise ForbiddenError(f"No tienes permiso para {module}")


GRANTS = {
    SST_LEADER: {"formatos": "manage", "gestion-formatos": "manage"},
    INSPECTOR: {"formatos": "manage"},
    OPERATOR: {"formatos": "manage"},
    READER: {"formatos": "read"},
    ENVIRONMENTAL_LEADER: {"formatos": "manage", "gestion-formatos": "manage"},
    ENVIRONMENTAL_INSPECTOR: {"formatos": "manage"},
}


def build_service(repository=None, files=None, areas=None) -> SigFormatService:
    areas = areas or FakeAreas(GRANTS)
    return SigFormatService(
        repository=repository or FakeRepository(),
        files=files or FakeFiles(),
        workbooks=OpenpyxlWorkbookCodec(ALL_BINDINGS),
        sites=FakeSites(),
        registrars=PermissionPolicy(areas, None, "formatos"),
        managers=PermissionPolicy(areas, None, "gestion-formatos"),
        max_upload_bytes=5 * 1024 * 1024,
        indicator_sheet=write_indicator,
        today=lambda: TODAY,
    )


@pytest.fixture
def repository() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def files() -> FakeFiles:
    return FakeFiles()


@pytest.fixture
def service(repository, files) -> SigFormatService:
    return build_service(repository, files)


def now() -> datetime:
    return datetime.now(UTC)
