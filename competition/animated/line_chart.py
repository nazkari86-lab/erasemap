"""Native line charts with their data inside the presentation."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from deck import INK, PAPER, Slide, box, cm, make, style
from native_chart import CHART_MIME, _font

COLORS = ("#305C78", "#AF533C", "#18816E", "#796391")
SYMBOLS = ("diamond", "square", "arrow-up", "circle")


def insert_line_chart(
    slide: Slide,
    *,
    name: str,
    categories: list[str],
    series: list,
    y_min: int,
    y_max: int,
    y_step: int,
    colors: tuple[str, ...] = COLORS,
    paired: bool = False,
    value_labels: dict[int, set[int]] | None = None,
    x: int = 78,
    y: int = 236,
    w: int = 1280,
    h: int = 350,
) -> str:
    if (
        not name.isascii()
        or not name.isalnum()
        or len(set(categories)) != len(categories)
        or not 2 <= len(series) <= (25 if paired else len(colors))
        or (paired and len(categories) != 2)
        or any(len(v) != len(categories) for _, v in series)
    ):
        raise ValueError("Invalid line chart data")
    if any(not y_min <= value <= y_max for _, points in series for value in points):
        raise ValueError("Value outside the plotted scale")
    root = make(None, "office:document-content", {"office:version": "1.3"})
    auto = make(root, "office:automatic-styles")

    def cs(key, chart=None, graphic=None, font=0):
        element = style(auto, key, "chart")
        if chart:
            make(element, "style:chart-properties", chart)
        if graphic:
            make(element, "style:graphic-properties", graphic)
        if font:
            _font(element, font, INK)

    cream = {"draw:fill": "solid", "draw:fill-color": PAPER, "draw:stroke": "none"}
    cs("Background", graphic=cream, font=16)
    cs("Wall", graphic=cream)
    cs("Plot", {"chart:lines": "true", "chart:interpolation": "none"}, cream)
    axis = {"draw:stroke": "solid", "svg:stroke-color": "#A8AEA2", "svg:stroke-width": "0.016cm"}
    ticks = {
        "chart:display-label": "true",
        "chart:tick-marks-major-inner": "false",
        "chart:tick-marks-major-outer": "false",
        "chart:text-overlap": "false",
    }
    cs("Horizontal", ticks, axis, 14)
    cs(
        "Vertical",
        ticks
        | {
            "chart:minimum": str(y_min),
            "chart:maximum": str(y_max),
            "chart:interval-major": str(y_step),
        },
        axis,
        15,
    )
    cs(
        "Grid",
        graphic={
            "draw:stroke": "solid",
            "svg:stroke-color": "#CFD2C7",
            "svg:stroke-width": "0.018cm",
        },
    )
    cs("Legend", graphic=cream, font=16)
    if value_labels:
        cs("ValueLabel", {"chart:data-label-number": "value", "chart:label-position": "top"},
           font=14)
    for i in range(len(series)):
        color = "#689286" if paired else colors[i]
        cs(
            "S" + str(i),
            {
                "chart:lines": "true",
                "chart:symbol-type": "named-symbol",
                "chart:symbol-name": "circle" if paired else SYMBOLS[i],
                "chart:symbol-width": "0.13cm" if paired else "0.22cm",
                "chart:symbol-height": "0.13cm" if paired else "0.22cm",
            },
            {
                "draw:stroke": "solid",
                "svg:stroke-width": "0.023cm" if paired else "0.068cm",
                "svg:stroke-color": color,
                "draw:fill": "solid",
                "draw:fill-color": color,
            },
        )
    node = make(
        make(make(root, "office:body"), "office:chart"),
        "chart:chart",
        {
            "chart:class": "chart:line",
            "chart:style-name": "Background",
            "svg:width": cm(w),
            "svg:height": cm(h),
            "xlink:type": "simple",
            "xlink:href": ".",
        },
    )
    if not paired:
        make(node, "chart:legend", {
            "chart:legend-position": "end",
            "chart:legend-align": "center",
            "chart:style-name": "Legend",
        })
    n = len(categories) + 1
    plot = make(
        node,
        "chart:plot-area",
        {
            "chart:style-name": "Plot",
            "table:cell-range-address": f"local-table.A1:{chr(65 + len(series))}{n}",
            "chart:data-source-has-labels": "both",
        },
    )
    hor = make(
        plot,
        "chart:axis",
        {"chart:dimension": "x", "chart:name": "x", "chart:style-name": "Horizontal"},
    )
    make(hor, "chart:categories", {"table:cell-range-address": f"local-table.$A$2:.$A${n}"})
    vert = make(
        plot,
        "chart:axis",
        {"chart:dimension": "y", "chart:name": "y", "chart:style-name": "Vertical"},
    )
    make(vert, "chart:grid", {"chart:class": "major", "chart:style-name": "Grid"})
    for i in range(len(series)):
        col = chr(66 + i)
        item = make(
            plot,
            "chart:series",
            {
                "chart:class": "chart:line",
                "chart:style-name": "S" + str(i),
                "chart:values-cell-range-address": f"local-table.${col}$2:.${col}${n}",
                "chart:label-cell-address": f"local-table.${col}$1",
            },
        )
        if value_labels and i in value_labels:
            for k in range(len(categories)):
                attrs = {"chart:style-name": "ValueLabel"} if k in value_labels[i] else {}
                make(item, "chart:data-point", attrs)
    make(plot, "chart:wall", {"chart:style-name": "Wall"})
    table = make(node, "table:table", {"table:name": "local-table"})
    make(make(table, "table:table-header-columns"), "table:table-column")
    make(
        make(table, "table:table-columns"),
        "table:table-column",
        {"table:number-columns-repeated": str(len(series))},
    )
    hdr = make(make(table, "table:table-header-rows"), "table:table-row")

    def cell(row, value):
        attr = (
            {"office:value-type": "string"}
            if isinstance(value, str)
            else {"office:value-type": "float", "office:value": str(value)}
        )
        make(make(row, "table:table-cell", attr), "text:p", text=str(value))

    for value in ["Наблюдение", *(label for label, _ in series)]:
        cell(hdr, value)
    rows = make(table, "table:table-rows")
    for k, label in enumerate(categories):
        row = make(rows, "table:table-row")
        cell(row, label)
        for _, values in series:
            cell(row, values[k])
    member = name + "/content.xml"
    slide.deck.embedded_files[member] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    slide.deck.embedded_media.update({name + "/": CHART_MIME, member: "text/xml"})
    key, frame = slide._object("draw:frame", box(x, y, w, h), name)
    make(
        frame,
        "draw:object",
        {
            "xlink:href": "./" + name,
            "xlink:type": "simple",
            "xlink:show": "embed",
            "xlink:actuate": "onLoad",
        },
    )
    make(frame, "svg:desc", text="; ".join(label for label, _ in series))
    return key


def attach_line_workbooks(path: Path) -> None:
    """Link an Excel workbook to each line chart exported by LibreOffice."""
    from xml.dom import minidom

    from openpyxl import Workbook

    ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    with ZipFile(path) as source:
        files = {n: source.read(n) for n in source.namelist()}
    for file in list(files):
        if not file.startswith("ppt/charts/chart") or not file.endswith(".xml"):
            continue
        xml = minidom.parseString(files[file])
        if not xml.getElementsByTagNameNS(ns, "lineChart") or xml.getElementsByTagNameNS(
            ns, "externalData"
        ):
            continue
        book = Workbook()
        sheet = book.active
        sheet.title = "Observations"
        headers = ["Наблюдение"]
        categories = None
        columns = []
        for i, ser in enumerate(xml.getElementsByTagNameNS(ns, "ser")):
            col = chr(66 + i)

            def ref(tag, formula, ser=ser):
                entry = ser.getElementsByTagNameNS(ns, tag)[0]
                elem = entry.getElementsByTagNameNS(ns, "f")[0]
                elem.firstChild.data = formula
                return [v.firstChild.data for v in entry.getElementsByTagNameNS(ns, "v")]

            headers.extend(ref("tx", "Observations!$" + col + "$1"))
            size = len(ser.getElementsByTagNameNS(ns, "val")[0].getElementsByTagNameNS(ns, "v"))
            labels = ref("cat", f"Observations!$A$2:$A${size + 1}")
            if categories is not None and categories != labels:
                raise ValueError("Mismatched categories")
            categories = labels
            columns.append(
                [float(v) for v in ref("val", f"Observations!${col}$2:${col}${size + 1}")]
            )
        sheet.append(headers)
        for vals in zip(categories, *columns, strict=True):
            sheet.append(vals)
        buf = BytesIO()
        book.save(buf)
        name = Path(file).stem + "-data.xlsx"
        files["ppt/embeddings/" + name] = buf.getvalue()
        rpath = "ppt/charts/_rels/" + Path(file).name + ".rels"
        refs = minidom.parseString(files.get(rpath, f'<Relationships xmlns="{pkg}"/>'.encode()))
        rid = "rIdWorkbook"
        link = refs.createElementNS(pkg, "Relationship")
        for key, value in (
            ("Id", rid),
            ("Type", rel + "/package"),
            ("Target", "../embeddings/" + name),
        ):
            link.setAttribute(key, value)
        refs.documentElement.appendChild(link)
        files[rpath] = refs.toxml(encoding="utf-8")
        ext = xml.createElementNS(ns, "c:externalData")
        ext.setAttribute("xmlns:c", ns)
        ext.setAttribute("xmlns:r", rel)
        ext.setAttributeNS(rel, "r:id", rid)
        xml.documentElement.appendChild(ext)
        files[file] = xml.toxml(encoding="utf-8")
        if b'Extension="xlsx"' not in files["[Content_Types].xml"]:
            typ = (b'<Default Extension="xlsx" ContentType="application/'
                   b'vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>')
            files["[Content_Types].xml"] = files["[Content_Types].xml"].replace(
                b"</Types>", typ + b"</Types>"
            )
    with ZipFile(path, "w", ZIP_DEFLATED) as dest:
        for file, data in files.items():
            dest.writestr(file, data)
