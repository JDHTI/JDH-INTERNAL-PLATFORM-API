"""The rules of Nivel de servicio de proveedores: order numbers, original orders, the status of a
line and the delivery times workbook."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

import openpyxl
import pytest

from app.core.errors import InvalidInputError
from app.modules.supplier_service_level.domain.entities import (
    LATE,
    NO_ENTRY,
    NO_LEAD_TIME,
    ON_TIME,
    REFERENCE_FOUND,
    REFERENCE_NONE,
    REFERENCE_REVIEW,
    Totals,
    check_original,
    deadline,
    delivery_status,
    normalize_co,
    normalize_nit,
    order_document,
    resolve_original,
)
from app.modules.supplier_service_level.infrastructure.lead_time_file import (
    read_lead_time_workbook,
)
from tests.modules.supplier_service_level.fakes import header


@pytest.mark.parametrize(
    ("typed", "document"),
    [
        ("ODC-00035123", "ODC-35123"),
        ("odc 35123", "ODC-35123"),
        ("OC-35123", "ODC-35123"),
        ("195290         ", "ODC-195290"),
        ("OCI-0012", "OCI-12"),
        ("FE190", None),
        ("ASIGNACION", None),
        ("", None),
        (None, None),
    ],
)
def test_an_order_number_is_written_as_the_warehouse_does(typed, document) -> None:
    assert order_document(typed) == document


def test_co_and_nit_are_normalized_like_the_area_files() -> None:
    assert normalize_co("1") == "001"
    assert normalize_co(9) == "009"
    assert normalize_co("201") == "201"
    assert normalize_nit("860002130-1") == "860002130"
    assert normalize_nit(860002130.0) == "860002130"
    assert normalize_nit("") is None


def _lookup(*headers):
    def find(document: str):
        return [item for item in headers if item.document == document]

    return find


def test_a_reference_to_an_older_order_of_the_supplier_gives_its_date() -> None:
    original = header("ODC-35000", ordered_on=date(2026, 10, 20))
    elsewhere = header("ODC-35000", co="002", ordered_on=date(2026, 10, 25))
    order = header("ODC-35123", ordered_on=date(2026, 11, 13), reference="35000")

    found = resolve_original(order, _lookup(original, elsewhere))

    assert found.status == REFERENCE_FOUND
    # The same C.O. first.
    assert found.original == original


def test_the_chain_of_references_is_followed_to_the_first_order() -> None:
    first = header("ODC-10", ordered_on=date(2026, 10, 1))
    second = header("ODC-20", ordered_on=date(2026, 10, 15), reference="ODC-10")
    third = header("ODC-30", ordered_on=date(2026, 11, 1), reference="20")
    # A circle never loops.
    loop = header("ODC-10", co="002", ordered_on=date(2026, 9, 1), reference="ODC-30")

    found = resolve_original(third, _lookup(first, second, loop))

    assert found.original == first


@pytest.mark.parametrize(
    ("candidate", "status"),
    [
        (header("ODC-35000", nit="900000001", ordered_on=date(2026, 10, 1)), REFERENCE_REVIEW),
        (header("ODC-35000", ordered_on=date(2026, 12, 1)), REFERENCE_REVIEW),
        (None, REFERENCE_REVIEW),
    ],
)
def test_a_reference_that_is_not_an_older_order_of_the_supplier_is_to_review(
    candidate, status
) -> None:
    order = header("ODC-35123", ordered_on=date(2026, 11, 13), reference="35000")
    lookup = _lookup(*([candidate] if candidate else []))

    assert resolve_original(order, lookup).status == status


def test_a_reference_that_is_not_an_order_is_ignored() -> None:
    order = header("ODC-35123", reference="ASIGNACION")

    assert resolve_original(order, _lookup()).status == REFERENCE_NONE


def test_a_manual_original_order_is_checked() -> None:
    order = header("ODC-35123", ordered_on=date(2026, 11, 13))

    check_original(order, header("ODC-35000", ordered_on=date(2026, 11, 1)))
    with pytest.raises(ValueError, match="no existe"):
        check_original(order, None)
    with pytest.raises(ValueError, match="otro proveedor"):
        check_original(order, header("ODC-35000", nit="1"))
    with pytest.raises(ValueError, match="misma orden"):
        check_original(order, order)
    with pytest.raises(ValueError, match="posterior"):
        check_original(order, header("ODC-35999", ordered_on=date(2026, 11, 20)))


def test_the_status_of_a_line() -> None:
    ordered = date(2026, 11, 20)

    assert deadline(ordered, 5) == date(2026, 11, 25)
    assert delivery_status(date(2026, 11, 25), ordered, 5) == ON_TIME
    assert delivery_status(date(2026, 11, 26), ordered, 5) == LATE
    assert delivery_status(None, ordered, 5) == NO_ENTRY
    assert delivery_status(date(2026, 11, 21), ordered, None) == NO_LEAD_TIME
    # Delivery the same day for a 0-day supplier.
    assert delivery_status(ordered, ordered, 0) == ON_TIME
    # Working days skip Sundays: Friday 2026-11-20 + 5 is Thursday the 26th.
    assert deadline(ordered, 5, business_days=True) == date(2026, 11, 26)
    assert delivery_status(date(2026, 11, 26), ordered, 5, business_days=True) == ON_TIME
    # A Saturday + 1 is the Monday; a Sunday + 6 is the Saturday.
    assert deadline(date(2026, 11, 21), 1, business_days=True) == date(2026, 11, 23)
    assert deadline(date(2026, 11, 22), 6, business_days=True) == date(2026, 11, 28)


def test_the_kpis_are_lines_on_time_and_value_received() -> None:
    # The area's capture: 4,491 of 5,758 lines; 6,000,822,430.26 pending of 16,947,182,620.
    totals = Totals(
        lines=5758,
        on_time=4491,
        late=819,
        value=Decimal("16947182620"),
        value_pending=Decimal("6000822430.26"),
    )

    assert round(totals.lines_ratio * 100, 1) == Decimal("78.0")
    assert round(totals.value_ratio * 100, 1) == Decimal("64.6")
    assert Totals().lines_ratio is None and Totals().value_ratio is None


def _workbook(rows) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["C.O.", "Proveedor", "NIT", "Tiempo entrega (días)", "Tipo entrega"])
    for row in rows:
        sheet.append(row)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_the_delivery_times_workbook_is_read_like_the_areas() -> None:
    content = _workbook(
        [
            ["1", "COOPERATIVA COLANTA", "890904478", 2, "DIRECTA"],
            ["2", "SPARCOL CHEMICALS  LIFE SAS", "830070505", "", "TRASLADO"],
            ["2", "GRUPO FORTEX S.A.S", "900539512", 15, "INDIRECTA"],
            ["2", "GRUPO FORTEX S.A.S", "900539512", 20, "INDIRECTA"],
            ["3", "SIN TIPO", "800000001", 4, "AEREA"],
            ["", "SIN CO", "800000002", 4, "DIRECTA"],
            ["4", "MALOS DIAS", "800000003", "x", "DIRECTA"],
        ]
    )

    items, problems = read_lead_time_workbook(content)

    by_key = {(item.co, item.nit): item for item in items}
    assert by_key[("001", "890904478")].days == 2
    assert by_key[("002", "830070505")].days is None
    # A repeated C.O. + NIT keeps the last row.
    assert by_key[("002", "900539512")].days == 20
    assert by_key[("003", "800000001")].delivery_type is None
    assert len(items) == 4
    assert len(problems) == 3


def test_a_workbook_without_the_columns_is_refused() -> None:
    book = openpyxl.Workbook()
    book.active.append(["Proveedor", "Días"])
    buffer = BytesIO()
    book.save(buffer)

    with pytest.raises(InvalidInputError, match="Faltan columnas"):
        read_lead_time_workbook(buffer.getvalue())
    with pytest.raises(InvalidInputError, match="Excel"):
        read_lead_time_workbook(b"not a workbook")
