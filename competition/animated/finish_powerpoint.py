"""Restore native figure colors and attach chart workbooks after an Impress PPTX export."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from deck import NS, q
from line_chart import attach_line_workbooks
from lxml import etree
from native_chart import attach_invoice_workbook

DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
PRESENTATION = "http://schemas.openxmlformats.org/presentationml/2006/main"
OOXML = {"a": DRAW, "p": PRESENTATION}
FIGURES = {q("draw:rect"), q("draw:ellipse"), q("draw:line")}


def set_solid(fill, color: str) -> None:
    if fill is None:
        raise ValueError("Expected an explicit solid fill for this exported figure")
    del fill[:]
    etree.SubElement(fill, f"{{{DRAW}}}srgbClr", val=color.removeprefix("#").upper())


def restore_colors(odp: Path, pptx: Path) -> None:
    with ZipFile(odp) as source:
        content = ET.fromstring(source.read("content.xml"))
    styles = {
        s.get(q("style:name")): s.find("style:graphic-properties", NS)
        for s in content.findall(".//style:style", NS)
        if s.get(q("style:family")) == "graphic"
    }
    slides = content.findall(".//draw:page", NS)
    with NamedTemporaryFile(dir=pptx.parent, suffix=".pptx", delete=False) as temp:
        tmp = Path(temp.name)
    try:
        with ZipFile(pptx) as exported, ZipFile(tmp, "w") as output:
            replacements = {}
            for i, slide in enumerate(slides, 1):
                name = f"ppt/slides/slide{i}.xml"
                doc = etree.fromstring(exported.read(name))
                originals = [x for x in slide.iter() if x.tag in FIGURES]
                targets = doc.xpath(
                    "(.//p:sp | .//p:cxnSp)[not(p:txBody//a:t/text())]", namespaces=OOXML
                )
                for original, shape in zip(originals, targets, strict=True):
                    nvpr = shape.find(".//p:cNvPr", OOXML)
                    if nvpr.get("name") != original.get(q("draw:name")):
                        raise ValueError(f"Unexpected shape order on slide {i}")
                    properties = styles[original.get(q("draw:style-name"))]
                    if properties.get(q("draw:fill")) == "solid":
                        set_solid(
                            shape.find("p:spPr/a:solidFill", OOXML),
                            properties.attrib[q("draw:fill-color")],
                        )
                    if properties.get(q("draw:stroke")) == "solid":
                        set_solid(
                            shape.find("p:spPr/a:ln/a:solidFill", OOXML),
                            properties.attrib[q("svg:stroke-color")],
                        )
                    if original.get(q("draw:corner-radius")):
                        radius, w, h = (
                            float(original.attrib[q(k)].removesuffix("cm"))
                            for k in ("draw:corner-radius", "svg:width", "svg:height")
                        )
                        adjustments = shape.find("p:spPr/a:prstGeom/a:avLst", OOXML)
                        if adjustments is not None:
                            del adjustments[:]
                            value = round(min(0.5, radius / min(w, h)) * 100000)
                            etree.SubElement(
                                adjustments, f"{{{DRAW}}}gd", name="adj", fmla=f"val {value}"
                            )
                replacements[name] = etree.tostring(doc, encoding="UTF-8", xml_declaration=True)
            for info in exported.infolist():
                output.writestr(info, replacements.get(info.filename) or exported.read(info))
        tmp.replace(pptx)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("odp", type=Path)
    parser.add_argument("pptx", type=Path)
    args = parser.parse_args()
    restore_colors(args.odp, args.pptx)
    attach_invoice_workbook(args.pptx)
    attach_line_workbooks(args.pptx)
