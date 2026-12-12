# ruff: noqa: RUF001
"""Editable Impress chart for the measured Chinook recovery experiment."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.dom import minidom
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from deck import NS, Slide, box, cm, make, style

for prefix in ("chart", "table"):
    NS[prefix] = f"urn:oasis:names:tc:opendocument:xmlns:{prefix}:1.0"
    ET.register_namespace(prefix, NS[prefix])

CHART_MIME = "application/vnd.oasis.opendocument.chart"


def _font(node: ET.Element, size: int, color: str, bold: bool = False) -> None:
    make(node, "style:text-properties", {
        "fo:font-family": "Arial", "fo:font-size": f"{size}pt", "fo:color": color,
        "fo:font-weight": "bold" if bold else "normal",
    })


def _chart_content(ordinary: int, guarded: int, target: int, w: float, h: float) -> bytes:
    root = make(None, "office:document-content", {"office:version": "1.3"})
    auto = make(root, "office:automatic-styles")
    sheet = style(auto, "Sheet", "chart")
    make(sheet, "style:graphic-properties", {
        "draw:fill": "solid", "draw:fill-color": "#F6F1E7", "draw:stroke": "none",
    })
    _font(sheet, 18, "#172B26")
    bars = style(auto, "Bars", "chart")
    make(bars, "style:chart-properties", {
        "chart:vertical": "true", "chart:gap-width": "85",
    })
    make(bars, "style:graphic-properties", {"draw:fill": "none", "draw:stroke": "none"})
    wall = style(auto, "Wall", "chart")
    make(wall, "style:graphic-properties", {
        "draw:fill": "solid", "draw:fill-color": "#F6F1E7", "draw:stroke": "none",
    })
    category = style(auto, "Category", "chart")
    make(category, "style:chart-properties", {
        "chart:display-label": "true", "chart:tick-marks-major-inner": "false",
        "chart:tick-marks-major-outer": "false", "chart:visible": "true",
    })
    make(category, "style:graphic-properties", {
        "draw:stroke": "solid", "svg:stroke-color": "#A1ADA4", "svg:stroke-width": "0.025cm",
    })
    _font(category, 19, "#172B26", True)
    value_axis = style(auto, "Value", "chart")
    make(value_axis, "style:chart-properties", {
        "chart:minimum": "0", "chart:maximum": str(target), "chart:interval-major": str(target),
        "chart:display-label": "false", "chart:visible": "true",
        "chart:tick-marks-major-inner": "false", "chart:tick-marks-major-outer": "false",
    })
    make(value_axis, "style:graphic-properties", {"draw:stroke": "none"})
    series_style = style(auto, "Numbers", "chart")
    make(series_style, "style:chart-properties", {
        "chart:data-label-number": "value", "chart:label-position": "outside",
    })
    _font(series_style, 25, "#172B26", True)
    for name, color in (("Guarded", "#176758"), ("Ordinary", "#AD452E")):
        point = style(auto, name, "chart")
        make(point, "style:graphic-properties", {
            "draw:fill": "solid", "draw:fill-color": color, "draw:stroke": "none",
        })
        _font(point, 25, color, True)

    body = make(make(root, "office:body"), "office:chart")
    chart = make(body, "chart:chart", {
        "chart:class": "chart:bar", "chart:style-name": "Sheet",
        "svg:width": cm(w), "svg:height": cm(h), "xlink:href": ".", "xlink:type": "simple",
    })
    plot = make(chart, "chart:plot-area", {
        "chart:style-name": "Bars", "table:cell-range-address": "local-table.A1:B3",
        "chart:data-source-has-labels": "both",
    })
    category_axis = make(plot, "chart:axis", {
        "chart:dimension": "x", "chart:name": "primary-x", "chart:style-name": "Category",
    })
    make(category_axis, "chart:categories", {
        "table:cell-range-address": "local-table.$A$2:.$A$3",
    })
    make(plot, "chart:axis", {
        "chart:dimension": "y", "chart:name": "primary-y", "chart:style-name": "Value",
    })
    series = make(plot, "chart:series", {
        "chart:class": "chart:bar", "chart:style-name": "Numbers",
        "chart:values-cell-range-address": "local-table.$B$2:.$B$3",
        "chart:label-cell-address": "local-table.$B$1",
    })
    for name in ("Guarded", "Ordinary"):
        make(series, "chart:data-point", {"chart:style-name": name})
    make(plot, "chart:wall", {"chart:style-name": "Wall"})

    table = make(chart, "table:table", {"table:name": "local-table"})
    make(make(table, "table:table-header-columns"), "table:table-column")
    make(make(table, "table:table-columns"), "table:table-column")
    header = make(make(table, "table:table-header-rows"), "table:table-row")
    for label in ("Восстановление", "Вернувшиеся счета"):
        make(make(header, "table:table-cell", {"office:value-type": "string"}), "text:p",
             text=label)
    rows = make(table, "table:table-rows")
    for label, value in (("С журналом", guarded), ("Обычный архив", ordinary)):
        row = make(rows, "table:table-row")
        make(make(row, "table:table-cell", {"office:value-type": "string"}), "text:p", text=label)
        number = make(row, "table:table-cell", {"office:value-type": "float",
                                                "office:value": str(value)})
        make(number, "text:p", text=str(value))
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def insert_invoice_chart(slide: Slide, case: dict, x: float, y: float,
                         w: float, h: float) -> str:
    """Return the animation target of a native chart linked to its embedded data table."""
    ordinary, guarded, target = (
        int(case[name]) for name in ("ordinary_returned", "guarded_returned", "target_invoices")
    )
    if target <= 0 or not (0 <= ordinary <= target and 0 <= guarded <= target):
        raise ValueError("Inconsistent invoice counts")
    folder = f"Chart{1 + sum(m == CHART_MIME for m in slide.deck.embedded_media.values())}"
    member = f"{folder}/content.xml"
    slide.deck.embedded_files[member] = _chart_content(ordinary, guarded, target, w, h)
    slide.deck.embedded_media.update({folder + "/": CHART_MIME, member: "text/xml"})
    key, frame = slide._object("draw:frame", box(x, y, w, h), "Возвращённые счета Chinook")
    make(frame, "draw:object", {
        "xlink:href": "./" + folder, "xlink:type": "simple",
        "xlink:show": "embed", "xlink:actuate": "onLoad",
    })
    make(frame, "svg:title", text="Возвращённые счета Chinook")
    make(frame, "svg:desc", text=f"Обычный архив — {ordinary} из {target}. "
         f"При восстановлении с журналом — {guarded} из {target}.")
    return key


_OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_PACKAGE_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_EXCEL_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def _workbook(series_name: str, categories: list[str], counts: list[int]) -> bytes:
    content_types = (
        f'<Types xmlns="{_PACKAGE_TYPES}">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{_EXCEL_MIME}.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        f'ContentType="{_EXCEL_MIME}.worksheet+xml"/>'
        '</Types>'
    )
    workbook = (
        f'<workbook xmlns="{_SHEET}" xmlns:r="{_OFFICE_REL}">'
        '<sheets><sheet name="Chinook" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )

    def link(kind: str, target: str) -> str:
        return (f'<Relationships xmlns="{_PACKAGE_REL}"><Relationship Id="rId1" '
                f'Type="{_OFFICE_REL}/{kind}" Target="{target}"/></Relationships>')

    def string_cell(address: str, value: str) -> str:
        return f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    rows = [
        '<row r="1">' + string_cell("A1", "Восстановление") + string_cell("B1", series_name)
        + '</row>',
    ]
    for idx, (category, number) in enumerate(zip(categories, counts, strict=True), 2):
        rows.append(f'<row r="{idx}">' + string_cell(f"A{idx}", category)
                    + f'<c r="B{idx}"><v>{number}</v></c></row>')
    worksheet = f'<worksheet xmlns="{_SHEET}"><sheetData>{"".join(rows)}</sheetData></worksheet>'
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", content_types)
        book.writestr("_rels/.rels", link("officeDocument", "xl/workbook.xml"))
        book.writestr("xl/workbook.xml", workbook)
        book.writestr("xl/_rels/workbook.xml.rels", link("worksheet", "worksheets/sheet1.xml"))
        book.writestr("xl/worksheets/sheet1.xml", worksheet)
    return output.getvalue()


def _sequence(series: minidom.Element, field: str) -> list[str]:
    node = series.getElementsByTagNameNS(_C, field)[0]
    return [v.firstChild.data for v in node.getElementsByTagNameNS(_C, "v")]


def attach_invoice_workbook(pptx_path: Path) -> None:
    """Attach the Excel data PowerPoint needs for Edit Data after LibreOffice export."""
    path = Path(pptx_path)
    with ZipFile(path) as package:
        for chart_path in package.namelist():
            if not (chart_path.startswith("ppt/charts/chart") and chart_path.endswith(".xml")):
                continue
            chart = minidom.parseString(package.read(chart_path))
            if chart.getElementsByTagNameNS(_C, "externalData"):
                continue
            series = chart.getElementsByTagNameNS(_C, "ser")
            if len(series) != 1:
                continue

            categories = _sequence(series[0], "cat")
            if categories != ["С журналом", "Обычный архив"]:
                continue
            counts = list(map(int, _sequence(series[0], "val")))
            content = _workbook(_sequence(series[0], "tx")[0], categories, counts)
            for field, address in (("tx", "$B$1"), ("cat", "$A$2:$A$3"), ("val", "$B$2:$B$3")):
                source = series[0].getElementsByTagNameNS(_C, field)[0]
                source.getElementsByTagNameNS(_C, "f")[0].firstChild.data = "Chinook!" + address
            rel_id = "rIdInvoiceData"
            external = chart.createElementNS(_C, "c:externalData")
            external.setAttributeNS(_OFFICE_REL, "r:id", rel_id)
            update = chart.createElementNS(_C, "c:autoUpdate")
            update.setAttribute("val", "0")
            external.appendChild(update)
            chart.documentElement.appendChild(external)
            chart_name = Path(chart_path).name
            rel_path = f"ppt/charts/_rels/{chart_name}.rels"
            rels = minidom.parseString(package.read(rel_path))
            link = rels.createElementNS(_PACKAGE_REL, "Relationship")
            link.setAttribute("Id", rel_id)
            link.setAttribute("Type", _OFFICE_REL + "/package")
            link.setAttribute("Target", "../embeddings/Chinook.xlsx")
            rels.documentElement.appendChild(link)
            types = minidom.parseString(package.read("[Content_Types].xml"))
            if not any(node.getAttribute("Extension") == "xlsx"
                       for node in types.getElementsByTagName("Default")):
                entry = types.createElementNS(_PACKAGE_TYPES, "Default")
                entry.setAttribute("Extension", "xlsx")
                entry.setAttribute("ContentType", _EXCEL_MIME + ".sheet")
                types.documentElement.appendChild(entry)
            replacements = {
                chart_path: chart.toxml(encoding="UTF-8"),
                rel_path: rels.toxml(encoding="UTF-8"),
                "[Content_Types].xml": types.toxml(encoding="UTF-8"),
            }
            with NamedTemporaryFile(dir=path.parent, suffix=".pptx", delete=False) as temporary:
                temporary_path = Path(temporary.name)
            try:
                with ZipFile(temporary_path, "w", ZIP_DEFLATED) as output:
                    for member in package.infolist():
                        output.writestr(member, replacements.get(member.filename)
                                        or package.read(member))
                    output.writestr("ppt/embeddings/Chinook.xlsx", content)
                temporary_path.replace(path)
            finally:
                temporary_path.unlink(missing_ok=True)
            return
