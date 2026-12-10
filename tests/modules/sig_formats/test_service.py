"""Use cases of the SIG formats with the repository and the document manager in memory."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.sig_formats.application.service import InspectionInput, Upload
from app.modules.sig_formats.domain.ports import InspectionFilters
from app.modules.sig_formats.infrastructure.workbook import OpenpyxlWorkbookCodec
from tests.modules.sig_formats.conftest import (
    INSPECTOR,
    OPERATOR,
    OUTSIDER,
    READER,
    SST_LEADER,
    TODAY,
    load_definition,
    person,
)
from tests.modules.sig_formats.samples import sample


def _command(code: str = "P.26.F.07", version: str = "02", **changes) -> InspectionInput:
    header, sections = sample(load_definition(code, version))
    values = {"inspected_on": TODAY, "header": header, "sections": sections, **changes}
    return InspectionInput(**values)


async def test_permissions_by_key(service) -> None:
    leader = await service.permissions(person(SST_LEADER))
    assert (leader.can_read, leader.can_register, leader.can_manage) == (True, True, True)
    inspector = await service.permissions(person(INSPECTOR))
    assert (inspector.can_read, inspector.can_register, inspector.can_manage) == (
        True,
        True,
        False,
    )
    reader = await service.permissions(person(READER))
    assert (reader.can_read, reader.can_register, reader.can_manage) == (True, False, False)
    outsider = await service.permissions(person(OUTSIDER))
    assert not outsider.can_read
    moderator = await service.permissions(person("mod@jdh.com.co", role="moderator"))
    assert (moderator.can_read, moderator.can_register, moderator.can_manage) == (
        True,
        False,
        False,
    )


async def test_the_menu_lists_the_seven_inspections_in_order(service) -> None:
    rows = await service.list_formats(person(READER))
    assert [fmt.code for fmt, _ in rows] == [f"P.26.F.0{n}" for n in range(1, 8)]
    assert {fmt.category_label for fmt, _ in rows} == {"Inspecciones"}
    with pytest.raises(ForbiddenError):
        await service.list_formats(person(OUTSIDER))


async def test_an_inspection_keeps_who_registered_it_and_gets_a_consecutive(service) -> None:
    inspector = person(INSPECTOR)
    first = await service.register(inspector, "techos-estructura", _command())
    second = await service.register(inspector, "P.26.F.07", _command(inspector_name="Luis Mora"))

    assert first.consecutive == "P.26.F.07-00001"
    assert second.consecutive == "P.26.F.07-00002"
    assert first.registered_by_email == INSPECTOR
    assert first.registered_by_id == inspector.user_id
    assert first.inspector_name == inspector.display_name
    assert second.inspector_name == "Luis Mora"
    assert first.version == "02" and first.source == "app"
    assert first.site == "Bogotá"
    assert first.score is not None

    other = await service.register(person(OPERATOR), "extintores", _command("P.26.F.01", "03"))
    assert other.consecutive == "P.26.F.01-00001"

    page = await service.list_inspections(person(READER), "techos-estructura", InspectionFilters())
    assert [item.number for item in page.items] == [2, 1] or page.total == 2


async def test_who_may_not_register_and_what_is_refused(service) -> None:
    with pytest.raises(ForbiddenError):
        await service.register(person(READER), "extintores", _command("P.26.F.01", "03"))
    with pytest.raises(InvalidInputError, match="futura"):
        await service.register(
            person(INSPECTOR), "techos-estructura", _command(inspected_on=TODAY + timedelta(1))
        )
    with pytest.raises(NotFoundError):
        await service.register(person(INSPECTOR), "no-existe", _command())
    header, sections = sample(load_definition("P.26.F.07", "02"))
    del header["sede"]
    with pytest.raises(InvalidInputError, match="Sede"):
        await service.register(
            person(INSPECTOR),
            "techos-estructura",
            InspectionInput(inspected_on=TODAY, header=header, sections=sections),
        )


async def test_only_a_manager_voids_and_a_void_leaves_the_figures(service) -> None:
    inspection = await service.register(person(INSPECTOR), "techos-estructura", _command())
    with pytest.raises(ForbiddenError):
        await service.void(person(INSPECTOR), inspection.id, "Duplicada")
    voided = await service.void(person(SST_LEADER), inspection.id, "  Registrada   dos veces ")
    assert voided.void_reason == "Registrada dos veces" and voided.voided_by == SST_LEADER
    with pytest.raises(ConflictError):
        await service.void(person(SST_LEADER), inspection.id, "Otra vez")

    reader = person(READER)
    assert (await service.list_inspections(reader, None, InspectionFilters())).total == 0
    with_void = await service.list_inspections(reader, None, InspectionFilters(include_void=True))
    assert with_void.total == 1
    rows = await service.list_formats(reader)
    assert all(activity.inspections == 0 for _, activity in rows)


async def test_supports_go_to_the_folder_of_the_format(service, files) -> None:
    inspector = person(INSPECTOR)
    inspection = await service.register(inspector, "techos-estructura", _command())

    file = await service.attach(inspector, inspection.id, Upload("foto.jpg", b"jpeg"))

    code, name, _, tags = files.stored[file.document_id]
    assert code == "P.26.F.07"
    assert name.startswith("P.26.F.07-00001 foto")
    assert "p.26.f.07-00001" in tags
    assert file.kind == "soporte"
    # Another registrant may not attach to it; a manager may and removes it.
    with pytest.raises(ForbiddenError):
        await service.attach(person(OPERATOR), inspection.id, Upload("x.jpg", b"x"))
    await service.attach(person(SST_LEADER), inspection.id, Upload("acta.pdf", b"pdf"))
    link = await service.file_link(person(READER), inspection.id, file.document_id, True)
    assert str(file.document_id) in link.url
    with pytest.raises(ForbiddenError):
        await service.detach(inspector, inspection.id, file.document_id)
    await service.detach(person(SST_LEADER), inspection.id, file.document_id)
    assert file.document_id in files.discarded
    with pytest.raises(InvalidInputError):
        await service.attach(inspector, inspection.id, Upload("vacio.jpg", b""))


async def test_the_original_sheet_is_shipped_and_can_be_replaced(service, files) -> None:
    content, filename = await service.template(person(READER), "extintores")
    assert filename == "P.26.F.01 Inspección extintores V03.xlsx"
    assert load_workbook(BytesIO(content)).active["S2"].value.startswith("Código: P.26.F.01")

    with pytest.raises(ForbiddenError):
        await service.upload_template(
            person(INSPECTOR), "extintores", None, Upload("f.xlsx", content)
        )
    with pytest.raises(InvalidInputError):
        await service.upload_template(person(SST_LEADER), "extintores", None, Upload("f.pdf", b"x"))
    version = await service.upload_template(
        person(SST_LEADER), "extintores", "03", Upload("Extintores V3 firmado.xlsx", content)
    )
    assert version.template_filename == "Extintores V3 firmado.xlsx"
    assert files.stored[version.template_document_id][3] == [
        "p.26.f.01",
        "formato original",
        "v03",
    ]
    _, filename = await service.template(person(READER), "extintores")
    assert filename == "Extintores V3 firmado.xlsx"
    with pytest.raises(NotFoundError):
        await service.template(person(READER), "extintores", "01")


async def test_an_inspection_exports_on_its_original_sheet(service) -> None:
    inspection = await service.register(person(INSPECTOR), "techos-estructura", _command())
    content, filename = await service.export(person(READER), inspection.id)
    assert filename == f"P.26.F.07-00001 Techos y estructura {TODAY}.xlsx"
    sheet = load_workbook(BytesIO(content)).active
    assert sheet["H7"].value == "Bogotá"
    with pytest.raises(NotFoundError):
        await service.export(person(READER), uuid4())


def _history() -> bytes:
    """A monthly P.26.F.04 sheet with two weeks rated and a third without its month."""

    workbook = load_workbook(BytesIO(OpenpyxlWorkbookCodec().bundled_template("P.26.F.04", "02")))
    ws = workbook.active
    ws["C6"] = "Octubre 2025"
    ws["J6"] = "Medellín"
    ws["C8"] = "Laura Ruiz"
    ws["C15"], ws["D15"] = 1, 0
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


async def test_a_historical_workbook_is_previewed_then_loaded_once(service, files) -> None:
    leader = person(SST_LEADER)
    upload = Upload("IyE octubre 2025.xlsx", _history())

    with pytest.raises(ForbiddenError):
        await service.preview_import(person(INSPECTOR), "instalaciones-equipos", upload)
    preview = await service.preview_import(leader, "instalaciones-equipos", upload)
    assert [
        (row.label.rsplit("· ", 1)[1], row.inspected_on, row.error) for row in preview.rows
    ] == [
        ("semana 1", date(2025, 10, 1), None),
        ("semana 2", date(2025, 10, 8), None),
    ]
    assert preview.source_version == "02"
    assert not files.stored

    result = await service.run_import(leader, "instalaciones-equipos", upload)

    assert result.batch.created == 2 and result.batch.skipped == 0
    assert [i.consecutive for i in result.inspections] == [
        "P.26.F.04-00001",
        "P.26.F.04-00002",
    ]
    first = result.inspections[0]
    assert first.source == "importacion" and first.inspector_name == "Laura Ruiz"
    assert first.registered_by_email == SST_LEADER
    assert first.site == "Medellín"
    assert [f.kind for f in first.files] == ["original"]
    assert files.stored[first.files[0].document_id][3] == ["p.26.f.04", "histórico"]
    with pytest.raises(ConflictError):
        await service.run_import(leader, "instalaciones-equipos", upload)
    assert len(await service.list_imports(leader, "instalaciones-equipos")) == 1


async def test_an_import_without_dates_needs_a_fallback(service) -> None:
    workbook = load_workbook(BytesIO(OpenpyxlWorkbookCodec().bundled_template("P.26.F.07", "02")))
    ws = workbook.active
    ws["C17"] = "X"
    output = BytesIO()
    workbook.save(output)
    upload = Upload("techos.xlsx", output.getvalue())
    leader = person(SST_LEADER)

    preview = await service.preview_import(leader, "techos-estructura", upload)
    assert preview.rows[0].error and "fecha" in preview.rows[0].error
    with pytest.raises(InvalidInputError, match="Ninguna inspección"):
        await service.run_import(leader, "techos-estructura", upload)

    result = await service.run_import(leader, "techos-estructura", upload, date(2024, 5, 2))
    assert result.inspections[0].inspected_on == date(2024, 5, 2)
    assert result.inspections[0].inspector_name == "No registrado en el archivo"
