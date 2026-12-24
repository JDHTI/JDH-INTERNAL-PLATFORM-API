"""Opt-in: the SIG formats on PostgreSQL, with the seven formats of the migration.

Runs with ``SUPPORT_REQUEST_TEST_DATABASE_URL`` (a scratch database at the head revision).
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.infrastructure.database import Database
from app.modules.sig_formats.domain.definition import check
from app.modules.sig_formats.domain.entities import Inspection, InspectionImport
from app.modules.sig_formats.domain.ports import InspectionFilters
from app.modules.sig_formats.infrastructure.models import (
    SigInspectionImportModel,
    SigInspectionModel,
)
from app.modules.sig_formats.infrastructure.repository import SqlAlchemySigFormatRepository
from tests.modules.sig_formats.conftest import ENVIRONMENTAL_FORMATS
from tests.modules.sig_formats.samples import sample

pytestmark = pytest.mark.skipif(
    not os.getenv("SUPPORT_REQUEST_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)


@pytest.fixture
async def repository():
    database = Database(os.environ["SUPPORT_REQUEST_TEST_DATABASE_URL"])
    try:
        yield SqlAlchemySigFormatRepository(database)
    finally:
        await database.dispose()


def _inspection(fmt, inspected_on: date, site: str, import_id=None) -> Inspection:
    version = fmt.current
    header, sections = sample(version.definition)
    header["sede"] = site
    checked = check(version.definition, header, sections)
    return Inspection(
        id=uuid4(),
        format_id=fmt.id,
        format_code=fmt.code,
        format_version_id=version.id,
        version=version.version,
        inspected_on=inspected_on,
        inspector_name="Prueba repositorio",
        header=checked.header,
        sections=checked.sections,
        ok_count=checked.stats.ok,
        bad_count=checked.stats.bad,
        na_count=checked.stats.na,
        score=checked.stats.score,
        source="app" if import_id is None else "importacion",
        registered_by_id=uuid4(),
        registered_by_email="repo@jdh.com.co",
        registered_by_name="Repo",
        registered_at=datetime.now(UTC),
        site=site,
        subject=site,
        import_id=import_id,
    )


async def test_the_migrations_seed_the_formats_of_each_area(repository) -> None:
    everything = await repository.list_formats()
    environmental = [fmt for fmt in everything if fmt.area_slug == "ambiental"]
    assert sorted((fmt.code, fmt.slug, fmt.short_name) for fmt in environmental) == sorted(
        (code, slug, short_name) for code, slug, short_name, _ in ENVIRONMENTAL_FORMATS
    )
    assert all(fmt.is_exclusive and fmt.current is not None for fmt in environmental)
    assert await repository.owner_areas() == {"sst", "ambiental"}
    formats = [fmt for fmt in everything if fmt.area_slug == "sst"]
    assert not any(fmt.is_exclusive for fmt in formats)
    assert [fmt.code for fmt in formats] == [f"P.26.F.0{n}" for n in range(1, 8)]
    assert all(fmt.current is not None and fmt.current.is_current for fmt in formats)
    forklift = await repository.get_format("p.26.f.05")
    assert forklift.slug == "preoperacional-montacargas"
    assert forklift.current.version == "3"
    assert forklift.current.definition.section("cabina") is not None


async def test_inspections_are_numbered_filtered_voided_and_imported(repository) -> None:
    fmt = await repository.get_format("techos-estructura")
    site = f"Sede prueba {uuid4().hex[:6]}"
    batch_id = uuid4()
    try:
        first = (await repository.add_inspections([_inspection(fmt, date(2025, 1, 5), site)]))[0]
        batch = InspectionImport(
            id=batch_id,
            format_id=fmt.id,
            format_version_id=fmt.current.id,
            filename="historico.xlsx",
            document_id=None,
            imported_by_email="repo@jdh.com.co",
            imported_by_name="Repo",
            created_at=datetime.now(UTC),
            created=2,
            skipped=0,
            issues=("Hoja DATOS",),
            source_version="02",
            checksum=uuid4().hex,
        )
        imported = await repository.add_inspections(
            [
                _inspection(fmt, date(2024, 3, 1), site, batch_id),
                _inspection(fmt, date(2024, 2, 1), site, batch_id),
            ],
            batch=batch,
        )
        numbers = sorted(i.number for i in imported)
        assert numbers == [first.number + 1, first.number + 2]
        # Within one call the earlier date takes the lower number.
        assert min(imported, key=lambda i: i.inspected_on).number == first.number + 1

        page, total = await repository.list_inspections(
            InspectionFilters(format_id=fmt.id, site=site.upper()), 1, 10
        )
        assert total == 3
        assert [i.inspected_on for i in page] == [
            date(2025, 1, 5),
            date(2024, 3, 1),
            date(2024, 2, 1),
        ]
        by_consecutive, _ = await repository.list_inspections(
            InspectionFilters(text=first.consecutive), 1, 10
        )
        assert [i.id for i in by_consecutive] == [first.id]
        imports_only, _ = await repository.list_inspections(
            InspectionFilters(site=site, source="importacion"), 1, 10
        )
        assert len(imports_only) == 2
        period = InspectionFilters(
            format_ids=(fmt.id,), site=site, date_from=date(2024, 3, 1), date_to=date(2025, 12, 31)
        )
        every = await repository.every_inspection(period)
        assert [i.inspected_on for i in every] == [date(2024, 3, 1), date(2025, 1, 5)]
        assert await repository.every_inspection(InspectionFilters(format_ids=())) == []
        assert await repository.import_exists(fmt.id, batch.checksum)
        assert (await repository.list_imports(fmt.id))[0].issues == ("Hoja DATOS",)

        first.voided_at, first.voided_by, first.void_reason = datetime.now(UTC), "x", "prueba"
        await repository.void_inspection(first)
        _, after = await repository.list_inspections(InspectionFilters(site=site), 1, 10)
        assert after == 2
        stored = await repository.get_inspection(first.id)
        assert stored.void_reason == "prueba" and stored.sections == first.sections
        activity = await repository.activity()
        assert activity[fmt.id].inspections >= 2
    finally:
        async with repository.database.session_factory() as session, session.begin():
            await session.execute(delete(SigInspectionModel).where(SigInspectionModel.site == site))
            await session.execute(
                delete(SigInspectionImportModel).where(SigInspectionImportModel.id == batch_id)
            )
