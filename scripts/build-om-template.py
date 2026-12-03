"""Build the OM template (P.06.F.04) with the structure of Calidad's V1 and a clean layout.

    python scripts/build-om-template.py app/modules/pqrsf/assets/templates/om-p06-v03.docx \
        --version 03 --date 03-12-26

The V1 order is kept: internal number, business unit and report date, supplier and novelty,
«Causa de la OM» (eleven boxes), description with the products, «Acción tomada», photos,
observations and the signature of whoever follows the case. The V2 data (channel, pickup
order, invoice, classification, dependency, executive) sit in a «Datos del caso» grid.

The layout uses the platform's logo (``assets/images/jdh-logo-full-black.png``), JDH black
and greys, and Arial so the PDF converter (LibreOffice in Gotenberg) prints it the same.
Every value is a docxtpl mark; the list is ``TEMPLATE_FIELDS`` in
``app/modules/pqrsf/domain/improvement.py``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

_ROOT = Path(__file__).resolve().parents[1]
_LOGO = _ROOT / "app/modules/pqrsf/assets/images/jdh-logo-full-black.png"

BLACK = RGBColor(0x1D, 0x1D, 0x1B)
GREY = RGBColor(0x6B, 0x6B, 0x66)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FILL_DARK = "1D1D1B"
FILL_LIGHT = "F2F2F2"
BORDER = "D9D9D9"
FONT = "Arial"
# Usable width of an A4 page with 1.8 cm margins.
WIDTH = Cm(17.4)


def _shade(cell, fill: str) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def _borders(table, color: str = BORDER, size: int = 4) -> None:
    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single" if size else "nil")
        element.set(qn("w:sz"), str(size))
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color)
        borders.append(element)
    properties.append(borders)


def _cell_margins(table, top: int = 60, side: int = 100) -> None:
    properties = table._tbl.tblPr
    margins = OxmlElement("w:tblCellMar")
    for edge, value in (("top", top), ("bottom", top), ("left", side), ("right", side)):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:w"), str(value))
        element.set(qn("w:type"), "dxa")
        margins.append(element)
    properties.append(margins)


def _widths(table, widths: list) -> None:
    table.autofit = False
    for row in table.rows:
        for cell, width in zip(row.cells, widths, strict=False):
            cell.width = width


def _text(
    paragraph,
    text: str,
    *,
    size: float = 9,
    bold: bool = False,
    color: RGBColor = BLACK,
    italic: bool = False,
):
    run = paragraph.add_run(text)
    run.font.name = FONT
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color
    return run


def _spacing(paragraph, before: float = 0, after: float = 0) -> None:
    paragraph.paragraph_format.space_before = Pt(before)
    paragraph.paragraph_format.space_after = Pt(after)
    paragraph.paragraph_format.line_spacing = 1.1


def _write(cell, text: str, **style) -> None:
    paragraph = cell.paragraphs[0]
    _spacing(paragraph)
    _text(paragraph, text, **style)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def _section(document, title: str) -> None:
    """A section title: small caps-like label with a dark rule under it."""

    table = document.add_table(rows=1, cols=1)
    _borders(table, size=0)
    cell = table.rows[0].cells[0]
    _shade(cell, FILL_DARK)
    _write(cell, title.upper(), size=8.5, bold=True, color=WHITE)
    _cell_margins(table, top=50)
    _widths(table, [WIDTH])
    _gap(document, 2)


def _gap(document, points: float = 6) -> None:
    paragraph = document.add_paragraph()
    _spacing(paragraph)
    paragraph.paragraph_format.line_spacing = Pt(points)
    run = paragraph.add_run("")
    run.font.size = Pt(1)


def _grid(document, pairs: list[tuple[str, str]], columns: int = 2) -> None:
    """Label/value pairs in ``columns`` pairs per row; labels on a light fill."""

    rows = (len(pairs) + columns - 1) // columns
    table = document.add_table(rows=rows, cols=columns * 2)
    _borders(table)
    _cell_margins(table)
    label_width, value_width = Cm(3.3), WIDTH / columns - Cm(3.3)
    _widths(table, [label_width, value_width] * columns)
    for index, (label, value) in enumerate(pairs):
        row, column = divmod(index, columns)
        label_cell = table.rows[row].cells[column * 2]
        value_cell = table.rows[row].cells[column * 2 + 1]
        _shade(label_cell, FILL_LIGHT)
        _write(label_cell, label, size=8, bold=True, color=GREY)
        _write(value_cell, value, size=9)
    _gap(document)


def _header(document, version: str, issued: str) -> None:
    section = document.sections[0]
    header = section.header
    header.is_linked_to_previous = False
    table = header.add_table(rows=1, cols=3, width=WIDTH)
    _borders(table)
    _cell_margins(table, top=80)
    _widths(table, [Cm(5.2), Cm(7.6), Cm(4.6)])
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    logo, title, meta = table.rows[0].cells
    logo_paragraph = logo.paragraphs[0]
    logo_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    logo_paragraph.add_run().add_picture(str(_LOGO), width=Cm(4.2))
    logo.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    first = title.paragraphs[0]
    first.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _spacing(first)
    _text(first, "SISTEMA INTEGRADO DE GESTIÓN", size=8, bold=True, color=GREY)
    second = title.add_paragraph()
    second.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _spacing(second, before=2)
    _text(second, "OPORTUNIDAD DE MEJORA (OM)", size=12, bold=True)
    title.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    for position, (label, value) in enumerate(
        (("Código", "P.06.F.04"), ("Versión", version), ("Fecha", issued))
    ):
        paragraph = meta.paragraphs[0] if position == 0 else meta.add_paragraph()
        _spacing(paragraph)
        _text(paragraph, f"{label}: ", size=8, bold=True, color=GREY)
        _text(paragraph, value, size=8)
    meta.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    spacer = header.paragraphs[0]
    _spacing(spacer)


def _footer(document) -> None:
    footer = document.sections[0].footer
    paragraph = footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _spacing(paragraph)
    _text(
        paragraph,
        "Juan D. Hoyos Distribuciones S.A.S. · P.06.F.04 Oportunidad de mejora · OM {{ code }}",
        size=7,
        color=GREY,
    )


def _title(document) -> None:
    table = document.add_table(rows=1, cols=2)
    _borders(table, size=0)
    _cell_margins(table, top=110, side=140)
    _widths(table, [Cm(11.4), Cm(6.0)])
    left, right = table.rows[0].cells
    _shade(left, FILL_DARK)
    _shade(right, FILL_DARK)
    first = left.paragraphs[0]
    _spacing(first)
    _text(first, "OPORTUNIDAD DE MEJORA", size=13, bold=True, color=WHITE)
    second = left.add_paragraph()
    _spacing(second, before=1)
    _text(second, "Queja, reclamo o salida no conforme", size=8.5, color=WHITE)
    number = right.paragraphs[0]
    number.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _spacing(number)
    _text(number, "N.º interno", size=8, color=WHITE)
    code = right.add_paragraph()
    code.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _spacing(code)
    _text(code, "{{ code }}", size=15, bold=True, color=WHITE)
    for cell in (left, right):
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    _gap(document, 8)


def _boxes(document, variable: str, columns_text: str) -> None:
    """One row per box: ☒/☐ and its label, looping over ``variable``."""

    table = document.add_table(rows=3, cols=2)
    _borders(table)
    _cell_margins(table, top=40)
    _widths(table, [Cm(1.0), WIDTH - Cm(1.0)])
    table.rows[0].cells[0].paragraphs[0].add_run(f"{{%tr for item in {variable} %}}")
    mark, label = table.rows[1].cells
    mark.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    _write(mark, "{{ item.mark }}", size=11, bold=True)
    _write(label, columns_text, size=8.5)
    table.rows[2].cells[0].paragraphs[0].add_run("{%tr endfor %}")
    _gap(document)


def _block(document, label: str, mark: str) -> None:
    """A labelled free-text box (the mark is a multi-line ``Listing``)."""

    table = document.add_table(rows=2, cols=1)
    _borders(table)
    _cell_margins(table, top=70, side=120)
    _widths(table, [WIDTH])
    _shade(table.rows[0].cells[0], FILL_LIGHT)
    _write(table.rows[0].cells[0], label, size=8, bold=True, color=GREY)
    _write(table.rows[1].cells[0], mark, size=9)
    _gap(document)


def _products(document) -> None:
    headers = ("Referencia", "Descripción", "Lote", "Vencimiento", "Cantidad")
    widths = [Cm(2.4), Cm(7.6), Cm(2.8), Cm(2.6), Cm(2.0)]
    table = document.add_table(rows=4, cols=len(headers))
    _borders(table)
    _cell_margins(table, top=50)
    _widths(table, widths)
    for cell, text in zip(table.rows[0].cells, headers, strict=True):
        _shade(cell, FILL_LIGHT)
        _write(cell, text, size=8, bold=True, color=GREY)
    table.rows[1].cells[0].paragraphs[0].add_run("{%tr for p in products %}")
    for cell, mark in zip(
        table.rows[2].cells,
        ("{{ p.sku }}", "{{ p.description }}", "{{ p.lot }}", "{{ p.expiry }}", "{{ p.quantity }}"),
        strict=True,
    ):
        _write(cell, mark, size=8.5)
    table.rows[3].cells[0].paragraphs[0].add_run("{%tr endfor %}")
    _gap(document)


def _photos(document) -> None:
    paragraph = document.add_paragraph()
    _spacing(paragraph, after=4)
    _text(paragraph, "Fotos adjuntas: ", size=9, bold=True)
    _text(paragraph, "{{ has_photos }}", size=9)
    pictures = document.add_paragraph()
    pictures.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _spacing(pictures)
    pictures.add_run("{% for photo in photos %}{{ photo }}  {% endfor %}")
    _gap(document)


def _signature(document) -> None:
    lines = (
        ("__________________________________________", False, BLACK),
        ("{{ signer_name }}", True, BLACK),
        ("{{ signer_position }}", False, BLACK),
        ("Juan D. Hoyos Distribuciones", False, BLACK),
        ("Correo: {{ signer_email }}", False, GREY),
        ("Cel.: {{ signer_phone }}", False, GREY),
        ("Nombre y firma de quien hace el seguimiento", False, GREY),
    )
    for index, (text, bold, color) in enumerate(lines):
        paragraph = document.add_paragraph()
        _spacing(paragraph, before=18 if index == 0 else 0)
        _text(paragraph, text, size=8 if index == len(lines) - 1 else 9, bold=bold, color=color)


def build(output: Path, version: str, issued: str) -> None:
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.left_margin = section.right_margin = Cm(1.8)
    section.top_margin, section.bottom_margin = Cm(1.4), Cm(1.4)
    section.header_distance, section.footer_distance = Cm(0.8), Cm(0.7)
    normal = document.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(9)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    _header(document, version, issued)
    _footer(document)
    _title(document)
    _grid(
        document,
        [
            ("Unidad de negocio", "{{ site }} · {{ city }}"),
            ("Fecha de reporte", "{{ report_date }}"),
            ("Dirección", "{{ address }}"),
            ("Clasificación", "{{ classification }}"),
            ("Proveedor", "{{ supplier }}"),
            ("Cliente", "{{ customer }}"),
        ],
    )
    _section(document, "Novedad")
    _grid(
        document,
        [
            ("Novedad", "{{ novelty }}"),
            ("Causa", "{{ cause }}"),
            ("Medio de recibo", "{{ channel }}"),
            ("Dependencia", "{{ dependency }}"),
            ("Orden de recogida", "{{ pickup_order }}"),
            ("Documento", "{{ document_number }} · {{ document_date }}"),
            ("Usuario", "{{ requester }}"),
            ("Ejecutivo comercial", "{{ sales_executive }}"),
        ],
    )
    _section(document, "Causa de la OM (oportunidad de mejora)")
    _boxes(document, "om_causes", "{{ item.label }}")
    _section(document, "Descripción de la OM (oportunidad de mejora)")
    _block(document, "Descripción detallada", "{{ description }}")
    _products(document)
    _block(document, "Acciones inmediatas", "{{ immediate_actions }}")
    _block(document, "Solicitud al proveedor", "{{ request_note }}")
    _section(document, "Acción tomada")
    _boxes(document, "actions", "{{ item.label }}")
    _section(document, "Registro fotográfico")
    _photos(document)
    _section(document, "Observaciones")
    _block(document, "Observaciones", "{{ observations }}")
    _signature(document)
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", default="03", help="Version printed in the header")
    parser.add_argument("--date", default="03-12-26", help="Issue date printed in the header")
    arguments = parser.parse_args()
    build(arguments.output, arguments.version, arguments.date)
    print(f"Template written to {arguments.output}")


if __name__ == "__main__":
    main()
