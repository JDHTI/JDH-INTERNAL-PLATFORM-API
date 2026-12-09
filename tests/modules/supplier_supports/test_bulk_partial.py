"""Partial bulk load (2026-12-09): with ``skip_invalid`` the rows without errors load, the
others are left out with their reasons and can be downloaded to fix and upload again."""

from __future__ import annotations

import io
from datetime import date

import openpyxl
import pytest

from app.core.errors import NotFoundError
from app.modules.supplier_supports.application.bulk_jobs import DONE, SupportBulkJobs
from app.modules.supplier_supports.infrastructure.bulk_file import ERRORS_HEADER, errors_workbook
from tests.modules.supplier_supports.test_bulk_jobs import Later, MemoryStore, options
from tests.modules.supplier_supports.test_bulk_margins import xlsx

HEADER = "Clase apoyo,Tipo apoyo,Valor apoyo,Unidad valor,Fecha Inicio,Fecha Fin,NIT,SKU JDH\n"
ROW = "Apoyo táctico,% Apoyo en Costo,5%,Unidad,01/07/2026,31/12/2026,800116299,1128\n"
OTHER = ROW.replace("1128", "8749")
BAD = ROW.replace("800116299", "123").replace("1128", "3474")  # a customer that does not exist


async def load(bulk, manager, content: str, **kwargs):
    return await bulk.load(
        manager, "apoyos.csv", content.encode("utf-8"), supplier_code="233", **kwargs
    )


async def test_the_rows_without_errors_load_and_the_others_are_left_out(
    bulk, repo, manager
) -> None:
    content = HEADER + ROW + BAD + OTHER

    all_or_nothing = await load(bulk, manager, content, apply=True)
    assert all_or_nothing.blocked and not all_or_nothing.applied and repo.items == {}
    assert (all_or_nothing.rows_to_apply, all_or_nothing.excluded_rows) == (0, 0)

    simulated = await load(bulk, manager, content, skip_invalid=True)
    assert not simulated.blocked and not simulated.applied and simulated.skip_invalid
    assert (simulated.rows_to_apply, simulated.excluded_rows, simulated.to_create) == (2, 1, 2)
    assert [issue.row_number for issue in simulated.errors] == [3]

    applied = await load(bulk, manager, content, apply=True, skip_invalid=True)

    assert applied.applied and len(applied.created) == 2
    assert (applied.rows_to_apply, applied.excluded_rows) == (2, 1)
    assert sorted(item.data.product_sku for item in repo.items.values()) == ["1128", "8749"]
    assert applied.errors[0].row_number == 3 and applied.errors[0].field == "customer_nit"


async def test_nothing_loads_when_every_row_has_errors(bulk, repo, manager) -> None:
    report = await load(bulk, manager, HEADER + BAD, apply=True, skip_invalid=True)

    assert report.blocked and not report.applied and repo.items == {}
    assert (report.rows_to_apply, report.excluded_rows) == (0, 0)


async def test_with_rows_left_out_expire_missing_closes_nothing(bulk, repo, manager) -> None:
    await load(bulk, manager, HEADER + ROW + OTHER, apply=True)
    other = next(item for item in repo.items.values() if item.data.product_sku == "8749")

    report = await load(
        bulk, manager, HEADER + ROW + BAD, apply=True, expire_missing=True, skip_invalid=True
    )

    assert report.applied and report.expire_missing_skipped
    assert report.missing == 1 and report.to_expire == 0 and report.expired == []
    assert repo.items[other.id].data.valid_to == date(2026, 12, 31)
    # Without rows left out it closes what the file no longer brings, as before.
    clean = await load(
        bulk, manager, HEADER + ROW, apply=True, expire_missing=True, skip_invalid=True
    )
    assert not clean.expire_missing_skipped and clean.expired == [other.id]


async def test_the_rows_with_errors_come_back_as_they_came(bulk, manager) -> None:
    bulk.errors_writer = errors_workbook
    header = ["Clase apoyo", "Tipo apoyo", "Valor apoyo", "Unidad valor", "NIT", "SKU JDH"]
    good = ["Apoyo táctico", "% Apoyo en Costo", 0.05, "Unidad", 800116299, 1128]
    bad = ["Apoyo táctico", "% Apoyo en Costo", 0.05, "Unidad", 123, 3474]
    content = xlsx(header, good, bad, percent_columns=(3,))

    report, workbook = await bulk.load_with_errors(
        manager, "apoyos.xlsx", content, supplier_code="233", skip_invalid=True
    )

    assert report.has_errors_file and report.excluded_rows == 1 and workbook is not None
    sheet = openpyxl.load_workbook(io.BytesIO(workbook)).active
    assert [cell.value for cell in sheet[1]] == [*header, ERRORS_HEADER]
    (row,) = list(sheet.iter_rows(min_row=2))
    assert [cell.value for cell in row[:6]] == bad
    assert row[2].number_format == "0.00%"  # read back as 5 %, not 0,05 points
    assert row[6].value.startswith("NIT: ")
    # The direct load does not keep it: only a background one can be downloaded.
    direct = await bulk.load(manager, "apoyos.xlsx", content, supplier_code="233")
    assert not direct.has_errors_file


async def test_a_background_load_keeps_its_rows_with_errors(bulk, manager) -> None:
    bulk.errors_writer = errors_workbook
    later, store = Later(), ErrorsStore()
    jobs = SupportBulkJobs(bulk, store, start=later)
    content = (HEADER + ROW + BAD).encode()

    job = await jobs.submit(
        manager, "apoyos.csv", content, options(skip_invalid=True, supplier_code="233")
    )
    with pytest.raises(NotFoundError):
        await jobs.errors(manager, job.id)  # still in course
    await later.run()

    done = await jobs.get(manager, job.id)
    assert done.status == DONE and done.report["has_errors_file"]
    assert done.report["rows_to_apply"] == 1 and done.report["excluded_rows"] == 1
    sheet = openpyxl.load_workbook(io.BytesIO(await jobs.errors(manager, job.id))).active
    assert sheet.max_row == 2 and sheet.cell(row=1, column=9).value == ERRORS_HEADER

    clean = await jobs.submit(
        manager, "apoyos.csv", (HEADER + ROW).encode(), options(supplier_code="233")
    )
    await later.run()
    assert not (await jobs.get(manager, clean.id)).report["has_errors_file"]
    with pytest.raises(NotFoundError, match="no tiene filas con error"):
        await jobs.errors(manager, clean.id)


class ErrorsStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.errors: dict = {}

    async def save_errors(self, job_id, content: bytes) -> None:
        self.errors[job_id] = content

    async def get_errors(self, job_id):
        return self.errors.get(job_id)
