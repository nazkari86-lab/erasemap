# ruff: noqa: RUF001
"""Build editable widescreen Impress slides from pixel coordinates."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from motion import Cue, add_timing

W = 1440
H = 810
DARK = INK = "#102824"
PAPER = "#F6F1E7"
MUTED = "#46615A"
SOFT = "#A8C0B5"
LINE = "#B7C9BD"
MINT = "#72E1B9"
GREEN = "#007B68"
CORAL = "#AB402B"
SALMON = "#FF9D82"
WHITE = "#FFFDF6"

MIME = "application/vnd.oasis.opendocument.presentation"
NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "anim": "urn:oasis:names:tc:opendocument:xmlns:animation:1.0",
    "smil": "urn:oasis:names:tc:opendocument:xmlns:smil-compatible:1.0",
    "manifest": "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
    "xml": "http://www.w3.org/XML/1998/namespace",
    "xlink": "http://www.w3.org/1999/xlink",
}
for prefix, namespace in NS.items():
    ET.register_namespace(prefix, namespace)


def q(name: str) -> str:
    prefix, local = name.split(":", 1)
    return f"{{{NS[prefix]}}}{local}"


def make(
    parent: ET.Element | None,
    tag: str,
    attrs: Mapping[str, str] | None = None,
    text: str | None = None,
) -> ET.Element:
    values = {q(key): value for key, value in (attrs or {}).items()}
    node = ET.Element(q(tag), values) if parent is None else ET.SubElement(parent, q(tag), values)
    node.text = text
    return node


def cm(px: float) -> str:
    return f"{px * 33.8666666667 / W:.5f}cm"


def box(x: float, y: float, w: float, h: float) -> dict[str, str]:
    return {
        "svg:x": cm(x),
        "svg:y": cm(y),
        "svg:width": cm(w),
        "svg:height": cm(h),
    }


def style(parent: ET.Element, name: str, family: str) -> ET.Element:
    return make(parent, "style:style", {"style:name": name, "style:family": family})


def page_properties(parent: ET.Element, color: str) -> None:
    make(parent, "style:drawing-page-properties", {
        "draw:fill": "solid",
        "draw:fill-color": color,
        "presentation:background-visible": "true",
        "presentation:background-objects-visible": "false",
        "presentation:display-date-time": "false",
        "presentation:display-page-number": "false",
        "presentation:display-footer": "false",
        "presentation:transition-type": "manual",
    })


class Slide:
    def __init__(self, deck: Deck, index: int, name: str, dark: bool) -> None:
        self.deck = deck
        self.index = index
        self.name = name
        self.dark = dark
        self.node = make(deck.presentation, "draw:page", {
            "draw:name": name,
            "draw:master-page-name": "EraWide",
            "draw:style-name": "DarkPage" if dark else "PaperPage",
            "xml:id": f"page{index}",
        })
        self.objects: dict[str, ET.Element] = {}
        self.cues: list[Cue] = []
        self.notes: list[str] = []

    def _object(self, tag: str, attrs: dict[str, str], label: str) -> tuple[str, ET.Element]:
        key = f"s{self.index}obj{len(self.objects) + 1}"
        node = make(self.node, tag, {
            **attrs, "xml:id": key, "draw:name": label, "draw:layer": "layout",
        })
        self.objects[key] = node
        return key, node

    def text(
        self, x: float, y: float, w: float, h: float, text: str, size: float = 24,
        color: str | None = None, bold: bool = False, align: str = "left",
    ) -> str:
        color = color or (WHITE if self.dark else INK)
        para = self.deck.text_style(size, color, bold, align)
        result, frame = self._object("draw:frame", {
            **box(x, y, w, h), "draw:style-name": "TextFrame", "draw:text-style-name": para,
        }, text.split("\n")[0])
        body = make(frame, "draw:text-box")
        for line in text.split("\n"):
            make(body, "text:p", {"text:style-name": para}, line)
        return result

    def jump(self, x: float, y: float, width: float, label: str, destination: str) -> str:
        key = self.text(x, y, width, 51, label, size=20, color=GREEN, bold=True)
        paragraph = self.objects[key].find(".//" + q("text:p"))
        assert paragraph is not None
        paragraph.text = None
        make(paragraph, "text:a", {"xlink:type": "simple", "xlink:href": "#" + destination}, label)
        return key

    def rect(
        self, x: float, y: float, w: float, h: float, fill: str | None,
        stroke: str | None = None, radius: float = 0,
    ) -> str:
        props = {**box(x, y, w, h), "draw:style-name": self.deck.shape_style(fill, stroke, 2)}
        if radius:
            props["draw:corner-radius"] = cm(radius)
        return self._object("draw:rect", props, "Прямоугольник")[0]

    def circle(
        self, x: float, y: float, d: float, fill: str | None, stroke: str | None = None,
    ) -> str:
        return self._object("draw:ellipse", {
            **box(x, y, d, d), "draw:style-name": self.deck.shape_style(fill, stroke, 2),
        }, "Точка")[0]

    def line(
        self, x1: float, y1: float, x2: float, y2: float,
        color: str | None = None, width: float = 2,
    ) -> str:
        return self._object("draw:line", {
            "svg:x1": cm(x1), "svg:y1": cm(y1), "svg:x2": cm(x2), "svg:y2": cm(y2),
            "draw:style-name": self.deck.shape_style(None, color or LINE, width),
        }, "Линия")[0]

    def group(self, *ids: str, name: str | None = None) -> str:
        objects = [self.objects[key] for key in ids]
        position = min(list(self.node).index(node) for node in objects)
        key, group = self._object("draw:g", {}, name or "Группа")
        self.node.remove(group)
        for node in objects:
            self.node.remove(node)
            group.append(node)
        self.node.insert(position, group)
        return key

    def show(
        self, id: str, at: float = 0.15, duration: float = 0.36, effect: str = "fade",
    ) -> None:
        if id not in self.objects or effect not in {"fade", "appear", "wipe"}:
            raise ValueError(f"Invalid entrance effect at {self.name}: {effect} on {id}")
        self.cues.append(Cue(id, effect, at, duration))

    def move(
        self, id: str, dx: float, dy: float, at: float = 0, duration: float = 0.65,
    ) -> None:
        if id not in self.objects:
            raise ValueError(f"Invalid motion target at {self.name}: {id}")
        self.cues.append(Cue(id, "move", at, duration, dx / W, dy / H))

    def note(self, text: str) -> None:
        self.notes.append(text)

    def finish(self, total: int) -> None:
        if not self.notes or not self.cues:
            raise ValueError(f"Each slide needs notes and animation: {self.name}")
        if any(
            cue.at < 0 or cue.duration <= 0 or cue.at + cue.duration > 3.001
            for cue in self.cues
        ):
            raise ValueError(f"Animation exceeds the speaking window on {self.name}")
        footer = SOFT if self.dark else MUTED
        self.text(1210, 762, 134, 32, f"{self.index} / {total}", size=12, align="right",
                  color=footer)
        add_timing(self.node, self.cues)
        notes = make(self.node, "presentation:notes")
        make(notes, "draw:page-thumbnail", {
            **box(65, 55, 480, 270), "draw:page-number": str(self.index),
            "presentation:class": "page", "draw:layer": "layout",
        })
        frame = make(notes, "draw:frame", {
            **box(80, 420, 695, 710),
            "draw:layer": "layout",
            "presentation:class": "notes",
            "draw:style-name": "TextFrame",
        })
        body = make(frame, "draw:text-box")
        para = self.deck.text_style(14, INK, False, "left")
        for note in self.notes:
            for line in note.splitlines():
                make(body, "text:p", {"text:style-name": para}, line)


class Deck:
    def __init__(self) -> None:
        self.document = make(None, "office:document-content", {"office:version": "1.3"})
        font = make(self.document, "office:font-face-decls")
        make(font, "style:font-face", {
            "style:name": "Arial", "svg:font-family": "Arial",
            "style:font-family-generic": "swiss", "style:font-pitch": "variable",
        })
        self.auto = make(self.document, "office:automatic-styles")
        for name, color in (("PaperPage", PAPER), ("DarkPage", DARK)):
            page_properties(style(self.auto, name, "drawing-page"), color)
        text_frame = style(self.auto, "TextFrame", "graphic")
        make(text_frame, "style:graphic-properties", {
            "draw:stroke": "none", "draw:fill": "none",
            "draw:auto-grow-height": "true", "draw:auto-grow-width": "false",
            "draw:textarea-vertical-align": "top", "draw:textarea-horizontal-align": "left",
            "fo:padding-top": "0cm", "fo:padding-bottom": "0cm",
            "fo:padding-left": "0cm", "fo:padding-right": "0cm",
        })
        self.presentation = make(make(self.document, "office:body"), "office:presentation")
        self.slides: list[Slide] = []
        self.embedded_files: dict[str, bytes] = {}
        self.embedded_media: dict[str, str] = {}
        self.text_styles: dict[tuple[float, str, bool, str], str] = {}
        self.shape_styles: dict[tuple[str | None, str | None, float], str] = {}

    def slide(self, name: str, dark: bool = False) -> Slide:
        slide = Slide(self, len(self.slides) + 1, name, dark)
        self.slides.append(slide)
        return slide

    def text_style(self, size: float, color: str, bold: bool, align: str) -> str:
        key = (size, color, bold, align)
        if key not in self.text_styles:
            name = f"P{len(self.text_styles) + 1}"
            s = style(self.auto, name, "paragraph")
            make(s, "style:paragraph-properties", {
                "fo:line-height": "108%", "fo:margin-top": "0cm", "fo:margin-bottom": "0cm",
                "fo:margin-left": "0cm", "fo:margin-right": "0cm", "fo:text-align": align,
            })
            make(s, "style:text-properties", {
                "style:font-name": "Arial", "fo:font-family": "Arial",
                "fo:font-size": f"{size:g}pt", "fo:font-weight": "bold" if bold else "normal",
                "fo:color": color, "fo:language": "ru", "fo:country": "RU",
            })
            self.text_styles[key] = name
        return self.text_styles[key]

    def shape_style(self, fill: str | None, stroke: str | None, width: float) -> str:
        key = (fill, stroke, width)
        if key not in self.shape_styles:
            name = f"G{len(self.shape_styles) + 1}"
            props = {"draw:fill": "solid" if fill else "none",
                     "draw:stroke": "solid" if stroke else "none"}
            if fill:
                props["draw:fill-color"] = fill
            if stroke:
                props.update({"svg:stroke-color": stroke, "svg:stroke-width": cm(width)})
            make(style(self.auto, name, "graphic"), "style:graphic-properties", props)
            self.shape_styles[key] = name
        return self.shape_styles[key]

    def write(self, path: Path) -> None:
        if not self.slides:
            raise ValueError("No slides were authored")
        for slide in self.slides:
            slide.finish(len(self.slides))
        make(self.presentation, "presentation:settings", {
            "presentation:animations": "enabled",
            "presentation:transition-on-click": "enabled",
        })
        parts = {
            "content.xml": self.document,
            "styles.xml": document_styles(),
            "meta.xml": document_meta(),
        }
        manifest = make(None, "manifest:manifest", {"manifest:version": "1.3"})
        for name, media in [("/", MIME), *((name, "text/xml") for name in parts)]:
            make(manifest, "manifest:file-entry", {
                "manifest:full-path": name, "manifest:media-type": media,
            })
        for name, media in self.embedded_media.items():
            make(manifest, "manifest:file-entry", {
                "manifest:full-path": name, "manifest:media-type": media,
            })
        parts["META-INF/manifest.xml"] = manifest
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as out:
            out.writestr("mimetype", MIME, compress_type=ZIP_STORED)
            for name, data in self.embedded_files.items():
                out.writestr(name, data)
            for name, xml in parts.items():
                out.writestr(name, ET.tostring(xml, encoding="UTF-8", xml_declaration=True))


def document_styles() -> ET.Element:
    doc = make(None, "office:document-styles", {"office:version": "1.3"})
    styles = make(doc, "office:styles")
    page_properties(style(styles, "MasterPaper", "drawing-page"), PAPER)
    automatic = make(doc, "office:automatic-styles")
    wide = make(automatic, "style:page-layout", {"style:name": "Wide"})
    make(wide, "style:page-layout-properties", {
        **{f"fo:margin-{edge}": "0cm" for edge in ("top", "bottom", "left", "right")},
        "fo:page-width": cm(W), "fo:page-height": cm(H), "style:print-orientation": "landscape",
    })
    master = make(make(doc, "office:master-styles"), "style:master-page", {
        "style:name": "EraWide", "style:page-layout-name": "Wide", "draw:style-name": "MasterPaper",
    })
    make(master, "presentation:notes")
    return doc


def document_meta() -> ET.Element:
    doc = make(None, "office:document-meta", {"office:version": "1.3"})
    meta = make(doc, "office:meta")
    make(meta, "dc:title", text="EraSeMap. Проверяемое удаление данных")
    make(meta, "dc:creator", text="Нұрланұлы Дулат")
    make(meta, "dc:language", text="ru")
    make(meta, "dc:description",
         text="Научная защита о проверке удаления после восстановления и повторных операций.")
    return doc
