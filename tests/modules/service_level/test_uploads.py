"""The upload of the area's workbook of pending lines: reading, pairing and the service."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from uuid import uuid4

import openpyxl
import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.service_level.application.access import ServiceLevelAccess
from app.modules.service_level.application.uploads import ReasonUploadService
from app.modules.service_level.domain.uploads import (
    DONE,
    FAILED,
    PROCESSING,
    header_key,
    normalize_co,
    normalize_document,
    plan_upload,
)
from app.modules.service_level.infrastructure.reason_file import read_reason_workbook
from tests.modules.service_level.fakes import (
    NOW,
    FakePolicy,
    FakeRepository,
    FakeSource,
    line,
    make_service,
)

PERSON = Principal(uuid4(), "abastecimiento@jdh.com.co", "Abastecimiento", False)
REASONS = (("AGOTADO PROVEEDOR", "PROVEEDOR"), ("PENDIENTE POR ENCARGO (MTO)", "COMERCIAL"))
# The area's header, as in «PEDIDOS 10-2026.xlsx».
HEADER = (
    "C.O.",
    "Fecha",
    "Fecha actualización",
    "Nro documento",
    "Bodega",
    "PROVEEDOR",
    "Referencia",
    "Desc. item",
    "Cant, pedida",
    "Cant, remision",
    "Cant, pendiente",
    "Valor subtotal",
    "Observaciones",
    "yave",
    "Valor Pendiente",
    "MOTIVO",
    "RESPONSABLE",
    "ABCD",
)


def workbook(*rows: tuple, sheet: str = "Nivel de servicio") -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Resumen"
    book.active.append(("otra hoja",))
    data = book.create_sheet(sheet)
    data.append(HEADER)
    for co, day, document, sku, reason in rows:
        values = dict.fromkeys(HEADER)
        values.update(
            {
                "C.O.": co,
                "Fecha": day,
                "Nro documento": document,
                "Referencia": sku,
                "MOTIVO": reason,
                "Observaciones": "PENDIENTE" if reason else "COMPLETO",
            }
        )
        data.append(tuple(values[name] for name in HEADER))
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_documents_lose_their_padding_and_headers_their_accents() -> None:
    assert normalize_document("PV-00037152") == "PV-37152"
    assert normalize_document(" pvr-0000542 ") == "PVR-542"
    assert normalize_document("PV 2586830") == "PV-2586830"
    assert normalize_document("sin número") is None
    assert normalize_co(9) == "009" and normalize_co("001") == "001" and normalize_co("") is None
    assert header_key("Cant, pendiente") == "cantpendiente"
    assert header_key("Fecha actualización") == "fechaactualizacion"
    assert header_key("C.O.") == "co"


def test_the_reader_takes_the_rows_with_a_reason_from_the_area_sheet() -> None:
    content = workbook(
        ("001", "03/10/2026", "PV-02586830", "10089", "AGOTADO PROVEEDOR"),
        ("009", "30/09/2026", "PV-00037152", 25849, ""),
        ("001", "03/10/2026", "XX", "1", "AGOTADO PROVEEDOR"),
    )

    read = read_reason_workbook(content)

    assert read.rows == 3 and len(read.with_reason) == 1 and len(read.issues) == 1
    row = read.with_reason[0]
    assert (row.co, row.document, row.sku, row.day) == (
        "001",
        "PV-2586830",
        "10089",
        date(2026, 10, 3),
    )


def test_a_file_without_the_columns_is_refused() -> None:
    with pytest.raises(InvalidInputError):
        read_reason_workbook(b"not a workbook")
    book = openpyxl.Workbook()
    book.active.append(("C.O.", "Fecha"))
    buffer = BytesIO()
    book.save(buffer)
    with pytest.raises(InvalidInputError):
        read_reason_workbook(buffer.getvalue())


async def synced(*lines) -> FakeRepository:
    repository = FakeRepository(REASONS)
    await make_service(repository, FakeSource(*lines)).sync()
    return repository


async def test_the_plan_pairs_by_co_document_and_reference() -> None:
    repository = await synced(
        # The same document number in two C.O.: only the one of the row takes the reason.
        line("l1", order="101", co="001", sku="10089", ordered="3", dispatched="0"),
        line("l2", order="101", co="003", sku="10089", ordered="3", dispatched="0"),
        line("full", order="102", co="001", sku="7", ordered="2", dispatched="2"),
        line("mine", order="103", co="001", sku="8", ordered="2", dispatched="1"),
    )
    agotado = repository.reason("AGOTADO PROVEEDOR")
    encargo = repository.reason("PENDIENTE POR ENCARGO (MTO)")
    await repository.set_reasons(["mine"], agotado.id, None, "otra@jdh.com.co", NOW)
    read = read_reason_workbook(
        workbook(
            ("001", "20/11/2026", "PV-00000101", "10089", "agotado  proveedor"),
            ("001", "20/11/2026", "PV-102", "7", "AGOTADO PROVEEDOR"),
            ("001", "20/11/2026", "PV-103", "8", "PENDIENTE POR ENCARGO (MTO)"),
            ("001", "15/03/2025", "PV-999", "1", "AGOTADO PROVEEDOR"),
            ("001", "20/11/2026", "PV-101", "5", "NO EXISTE"),
            ("003", "20/11/2026", "PV-104", "9", "AGOTADO PROVEEDOR"),
            ("003", "20/11/2026", "PV-104", "9", "PENDIENTE POR ENCARGO (MTO)"),
        )
    )
    lines = await repository.lines_for_documents([row.document for row in read.with_reason])
    reasons = await repository.reasons(include_inactive=True)
    copied = await repository.loaded_months()

    kept = plan_upload(read, lines, reasons, overwrite=False, copied_months=copied)
    replaced = plan_upload(read, lines, reasons, overwrite=True, copied_months=copied)

    report = kept.report
    assert kept.assignments == {agotado.id: ["l1"]}
    assert (report.assigned, report.kept, report.not_pending) == (1, 1, 1)
    assert (report.not_found, report.unknown_reason, report.conflicts) == (1, 1, 2)
    # March 2025 is before the copy (it starts in September 2026 in these doubles).
    assert report.months_not_copied == ["2025-03"]
    assert report.months["2026-11"] == {"rows": 6, "matched": 3}
    assert replaced.assignments == {agotado.id: ["l1"], encargo.id: ["mine"]}

    # A reason the rules gave yields to the workbook's without overwriting (2026-12-18).
    repository.automatic.add("mine")
    lines = await repository.lines_for_documents([row.document for row in read.with_reason])
    automatic = plan_upload(read, lines, reasons, overwrite=False, copied_months=copied)
    assert automatic.assignments == {agotado.id: ["l1"], encargo.id: ["mine"]}


async def test_an_upload_runs_in_the_background_and_applies_when_asked() -> None:
    repository = await synced(line("l1", order="101", co="001", ordered="3", dispatched="1"))
    started = []
    service = ReasonUploadService(
        repository,
        ServiceLevelAccess(FakePolicy(True), FakePolicy(read=True)),
        read_reason_workbook,
        max_upload_bytes=1024 * 1024,
        start=lambda upload_id, work: started.append(work),
        clock=lambda: NOW,
    )
    content = workbook(("001", "20/11/2026", "PV-101", "1001", "AGOTADO PROVEEDOR"))

    simulated = await service.upload(PERSON, "PEDIDOS.xlsx", content, apply=False, overwrite=False)
    await started.pop()
    applied = await service.upload(PERSON, "PEDIDOS.xlsx", content, apply=True, overwrite=False)
    assert applied.status == PROCESSING
    await started.pop()

    first = await service.get(simulated.id)
    second = await service.get(applied.id)
    assert first.status == DONE and first.report["assigned"] == 1
    assert second.status == DONE and second.report["assigned"] == 1
    assert repository.line_reasons["l1"][0] == repository.reason("AGOTADO PROVEEDOR").id
    assert {item.id for item in await service.list()} == {applied.id, simulated.id}


async def test_a_bad_upload_fails_and_a_lost_one_shows_as_failed() -> None:
    repository = await synced()
    started = []
    clock = [NOW]
    service = ReasonUploadService(
        repository,
        ServiceLevelAccess(FakePolicy(True), FakePolicy(read=True)),
        read_reason_workbook,
        max_upload_bytes=1024,
        start=lambda upload_id, work: started.append(work),
        clock=lambda: clock[0],
    )

    with pytest.raises(InvalidInputError):
        await service.upload(PERSON, "pedidos.csv", b"x", apply=False, overwrite=False)
    with pytest.raises(InvalidInputError):
        await service.upload(PERSON, "pedidos.xlsx", b"x" * 2048, apply=False, overwrite=False)
    broken = await service.upload(PERSON, "pedidos.xlsx", b"x", apply=True, overwrite=False)
    await started.pop()
    lost = await service.upload(PERSON, "pedidos.xlsx", b"y", apply=True, overwrite=False)
    started.pop().close()  # the process died before running it
    clock[0] = NOW + timedelta(hours=1)

    assert (await service.get(broken.id)).status == FAILED
    assert (await service.get(broken.id)).error.startswith("El archivo no es")
    assert (await service.get(lost.id)).status == FAILED
    with pytest.raises(NotFoundError):
        await service.get(uuid4())
    reader = ReasonUploadService(
        repository,
        ServiceLevelAccess(FakePolicy(read=True), FakePolicy(read=True)),
        read_reason_workbook,
        max_upload_bytes=1024,
    )
    with pytest.raises(ForbiddenError):
        await reader.upload(PERSON, "pedidos.xlsx", b"x", apply=False, overwrite=False)
