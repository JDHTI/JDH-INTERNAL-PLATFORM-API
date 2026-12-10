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
from app.modules.sig_formats.domain.definition import parse_definition
from app.modules.sig_formats.domain.entities import (
    Format,
    FormatActivity,
    FormatVersion,
)
from app.modules.sig_formats.domain.ports import FileLink, StoredFile
from app.modules.sig_formats.infrastructure.workbook import OpenpyxlWorkbookCodec

DEFINITIONS = (
    Path(__file__).resolve().parents[3] / "app" / "modules" / "sig_formats" / "definitions"
)
TODAY = date(2026, 12, 10)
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
    for order, (code, slug, short_name, version) in enumerate(FORMATS, start=1):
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
                current=current,
                versions=(current,),
            )
        )
    return formats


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
            and (filters.include_void or not i.is_void)
            and (filters.site is None or (i.site or "").lower() == filters.site.lower())
            and (not filters.only_with_findings or i.bad_count > 0)
            and (filters.source is None or i.source == filters.source)
        ]
        items.sort(key=lambda i: (i.inspected_on, i.registered_at), reverse=True)
        return items[(page - 1) * size : page * size], len(items)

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

    async def require_permission(self, principal, area_slug, module, action="read") -> None:
        if not await self.allows(principal, area_slug, module, action):
            raise ForbiddenError(f"No tienes permiso para {module}")


GRANTS = {
    SST_LEADER: {"formatos": "manage", "gestion-formatos": "manage"},
    INSPECTOR: {"formatos": "manage"},
    OPERATOR: {"formatos": "manage"},
    READER: {"formatos": "read"},
}


def build_service(repository=None, files=None, areas=None) -> SigFormatService:
    areas = areas or FakeAreas(GRANTS)
    return SigFormatService(
        repository=repository or FakeRepository(),
        files=files or FakeFiles(),
        workbooks=OpenpyxlWorkbookCodec(),
        sites=FakeSites(),
        registrars=PermissionPolicy(areas, None, "formatos"),
        managers=PermissionPolicy(areas, None, "gestion-formatos"),
        max_upload_bytes=5 * 1024 * 1024,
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
