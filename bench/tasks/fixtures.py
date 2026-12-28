"""Files that the hard tasks are made of and are checked by: a small writer for PDF and ODS, and a reader for ODS."""

import datetime
import functools
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


class Pdf:
    """Pages of A4 with text, boxes, lines and pictures. y counts down from the top, all in points."""

    WIDTH, HEIGHT = 595, 842

    def __init__(self) -> None:
        self.pages: list[list[str]] = []
        self.images: list[tuple[int, int, bytes]] = []

    def page(self) -> None:
        self.pages.append([])

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 10,
        bold: bool = False,
        color: str = "#000000",
        right: bool = False,
    ) -> None:
        if right:
            x -= width_of(text, size, bold)
        data = (
            text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").decode("latin-1")
        )
        self.pages[-1].append(
            f"BT {rgb(color)} rg /F{2 if bold else 1} {size} Tf {x:.2f} {self.HEIGHT - y:.2f} Td ({data}) Tj ET"
        )

    def box(self, x: float, y: float, w: float, h: float, fill: str = "", line: str = "", width: float = 1) -> None:
        paint = "B" if fill and line else "f" if fill else "S"
        self.pages[-1].append(
            f"q {rgb(fill or line)} rg {rgb(line or fill)} RG {width} w {x} {self.HEIGHT - y - h} {w} {h} re {paint} Q"
        )

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = "#000000", width: float = 1) -> None:
        self.pages[-1].append(f"q {rgb(color)} RG {width} w {x1} {self.HEIGHT - y1} m {x2} {self.HEIGHT - y2} l S Q")

    def picture(self, x: float, y: float, w: float, h: float, size: tuple[int, int], pixels: bytes) -> None:
        """pixels: rows of red, green and blue."""
        self.images.append((*size, pixels))
        self.pages[-1].append(f"q {w} 0 0 {h} {x} {self.HEIGHT - y - h} cm /I{len(self.images)} Do Q")

    def bytes(self) -> bytes:
        objects: list[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        fonts = [
            add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{n} /Encoding /WinAnsiEncoding >>".encode())
            for n in ("Helvetica", "Helvetica-Bold")
        ]
        images = []
        for w, h, pixels in self.images:
            data = zlib.compress(pixels)
            images.append(
                add(
                    f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB /BitsPerComponent 8 "
                    f"/Filter /FlateDecode /Length {len(data)} >>\nstream\n".encode()
                    + data
                    + b"\nendstream"
                )
            )
        uses = f"/Font << /F1 {fonts[0]} 0 R /F2 {fonts[1]} 0 R >> /XObject << {' '.join(f'/I{i + 1} {n} 0 R' for i, n in enumerate(images))} >>"
        contents = [
            add(f"<< /Length {len(body)} >>\nstream\n".encode() + body + b"\nendstream")
            for body in ("\n".join(page).encode("latin-1") for page in self.pages)
        ]
        parent = len(objects) + len(contents) + 1
        pages = [
            add(
                f"<< /Type /Page /Parent {parent} 0 R /MediaBox [0 0 {self.WIDTH} {self.HEIGHT}] /Contents {c} 0 R /Resources << {uses} >> >>".encode()
            )
            for c in contents
        ]
        assert (
            add(f"<< /Type /Pages /Kids [{' '.join(f'{n} 0 R' for n in pages)}] /Count {len(pages)} >>".encode())
            == parent
        )
        root = add(f"<< /Type /Catalog /Pages {parent} 0 R >>".encode())
        out, places = io.BytesIO(), []
        out.write(b"%PDF-1.4\n")
        for i, body in enumerate(objects, 1):
            places.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
        table = out.tell()
        out.write(
            f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
            + "".join(f"{p:010} 00000 n \n" for p in places).encode()
        )
        out.write(f"trailer << /Size {len(objects) + 1} /Root {root} 0 R >>\nstartxref\n{table}\n%%EOF\n".encode())
        return out.getvalue()


@functools.cache
def letters(size: float, bold: bool) -> ImageFont.FreeTypeFont:
    """Liberation Sans, shipped in the folder fonts. The font that Pillow brings has no Danish letters."""
    return ImageFont.truetype(
        Path(__file__).resolve().parent / f"fonts/LiberationSans-{'Bold' if bold else 'Regular'}.ttf", size
    )


class Paper(Pdf):
    """The same pages, but printed and scanned again: grey pictures, a little crooked and with some dust, and no text."""

    def __init__(self, seed: int) -> None:
        super().__init__()
        self.sheets: list[Any] = []
        self.noise = np.random.default_rng(seed)

    SCALE = 150 / 72  # pixels for a point

    def page(self) -> None:
        self.sheets.append(Image.new("L", (1240, 1754), 250))

    @property
    def draw(self) -> ImageDraw.ImageDraw:
        return ImageDraw.Draw(self.sheets[-1])

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 10,
        bold: bool = False,
        color: str = "#000000",
        right: bool = False,
    ) -> None:
        font = letters(size * self.SCALE, bold)
        missing = {c for c in text if c != " " and bytes(font.getmask(c)) in (b"", bytes(font.getmask("\U0010fffe")))}
        assert not missing, f"the font has no shape for {missing}"
        at = x * self.SCALE - (font.getlength(text) if right else 0), y * self.SCALE
        self.draw.text(at, text, font=font, fill=self.grey(color), anchor="ls")

    def box(self, x: float, y: float, w: float, h: float, fill: str = "", line: str = "", width: float = 1) -> None:
        k = self.SCALE
        self.draw.rectangle(
            [x * k, y * k, (x + w) * k, (y + h) * k],
            fill=self.grey(fill) if fill else None,
            outline=self.grey(line) if line else None,
            width=max(1, round(width * k)),
        )

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = "#000000", width: float = 1) -> None:
        k = self.SCALE
        self.draw.line([x1 * k, y1 * k, x2 * k, y2 * k], fill=self.grey(color), width=max(1, round(width * k)))

    @staticmethod
    def grey(color: str) -> int:
        r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
        return max(35, (r * 30 + g * 59 + b * 11) // 100)

    def bytes(self) -> bytes:
        pages = []
        for sheet in self.sheets:
            turned = sheet.rotate(float(self.noise.uniform(-0.7, 0.7)), Image.Resampling.BICUBIC, fillcolor=235).filter(
                ImageFilter.GaussianBlur(0.7)
            )
            pixels = np.asarray(turned, dtype=float) + self.noise.normal(0, 9, (1754, 1240))
            pages.append(Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8)))
        return scanned(pages)


def rgb(color: str) -> str:
    return " ".join(f"{int(color[i : i + 2], 16) / 255:.3f}" for i in (1, 3, 5))


def width_of(text: str, size: float, bold: bool = False) -> float:
    """Good enough to set numbers flush right: the widths of Helvetica's digits and signs, and an average for the rest."""
    return (
        sum(
            0.278 if c in ".,: il" else 0.333 if c in "-()" else 0.556 if c.isdigit() else 0.61 if bold else 0.57
            for c in text
        )
        * size
    )


def scanned(pages: list[Any]) -> bytes:
    """A PDF whose pages are grey pictures of 1240 x 1754 pixels, 150 for an inch: a scan, without any text to copy."""
    pdf = Pdf()
    for im in pages:
        pdf.page()
        pdf.picture(0, 0, pdf.WIDTH, pdf.HEIGHT, im.size, im.convert("RGB").tobytes())
    return pdf.bytes()


# ---------------------------------------------------------------- ODS

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "chart": "urn:oasis:names:tc:opendocument:xmlns:chart:1.0",
    "number": "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0",
    "of": "urn:oasis:names:tc:opendocument:xmlns:of:1.2",
    "xlink": "http://www.w3.org/1999/xlink",
    "calcext": "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0",
}


def q(name: str) -> str:
    space, _, local = name.partition(":")
    return f"{{{NS[space]}}}{local}"


def ods(sheets: dict[str, list[list[Any]]], widths: list[float] | None = None) -> bytes:
    """A workbook with bold first rows. Styles have the names that LibreOffice gives them: with others it crashed as soon
    as it saved a chart (std::out_of_range in basic_string_view::substr). A text that starts with "=" is a formula in LibreOffice's notation, with its value:
    ("=[.E2]+[.F2]", 12.5)."""
    body = []
    for name, rows in sheets.items():
        lines = []
        for i, row in enumerate(rows):
            cells = []
            for value in row:
                bold = ' table:style-name="ce1"' if not i else ""
                formula = ""
                if isinstance(value, tuple):
                    formula, value = f' table:formula="of:{escape(value[0])}"', value[1]
                if value is None:
                    cells.append("<table:table-cell/>")
                elif isinstance(value, datetime.date):
                    cells.append(
                        f'<table:table-cell table:style-name="ce2" office:value-type="date" office:date-value="{value}"><text:p>{value}</text:p></table:table-cell>'
                    )
                elif isinstance(value, (int, float)):
                    style = ' table:style-name="ce3"' if isinstance(value, float) else ""
                    cells.append(
                        f'<table:table-cell{style}{formula} office:value-type="float" office:value="{value}"><text:p>{value}</text:p></table:table-cell>'
                    )
                else:
                    cells.append(
                        f'<table:table-cell{bold} office:value-type="string"><text:p>{escape(value)}</text:p></table:table-cell>'
                    )
            lines.append(f"<table:table-row>{''.join(cells)}</table:table-row>")
        columns = "".join(f'<table:table-column table:style-name="co{i + 1}"/>' for i in range(len(widths or [])))
        body.append(
            f'<table:table table:name="{escape(name)}">{columns or "<table:table-column/>"}{"".join(lines)}</table:table>'
        )
    spaces = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
    styles = (
        '<number:date-style style:name="N120"><number:year number:style="long"/><number:text>-</number:text><number:month number:style="long"/>'
        '<number:text>-</number:text><number:day number:style="long"/></number:date-style>'
        '<number:number-style style:name="N121"><number:number number:decimal-places="2" number:min-decimal-places="2" number:min-integer-digits="1"/></number:number-style>'
        '<style:style style:name="ce1" style:family="table-cell"><style:text-properties fo:font-weight="bold"/></style:style>'
        '<style:style style:name="ce2" style:family="table-cell" style:data-style-name="N120"/>'
        '<style:style style:name="ce3" style:family="table-cell" style:data-style-name="N121"/>'
        + "".join(
            f'<style:style style:name="co{i + 1}" style:family="table-column"><style:table-column-properties style:column-width="{w}cm"/></style:style>'
            for i, w in enumerate(widths or [])
        )
    )
    content = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {spaces} office:version="1.3"><office:automatic-styles>{styles}'
        f"</office:automatic-styles><office:body><office:spreadsheet>{''.join(body)}</office:spreadsheet></office:body></office:document-content>"
    )
    kind = "application/vnd.oasis.opendocument.spreadsheet"
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{kind}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), kind)
        z.writestr(
            zipfile.ZipInfo("content.xml"), content
        )  # without the time of day, so that it is the same file every time
        z.writestr(zipfile.ZipInfo("META-INF/manifest.xml"), manifest)
    return out.getvalue()


class Cell:
    def __init__(self, node: ET.Element, default_style: str) -> None:
        self.formula = node.get(q("table:formula"), "").partition(":")[2]
        self.style = node.get(q("table:style-name")) or default_style
        self.rule = node.get(q("table:content-validation-name"), "")
        note = node.find(q("office:annotation"))
        self.note = (
            " ".join(" ".join("".join(x.itertext()) for x in note.findall(q("text:p"))).split())
            if note is not None
            else ""
        )
        kind = node.get(q("office:value-type"))
        self.text = "\n".join("".join(p.itertext()) for p in node.findall(q("text:p")))
        self.value: Any = None
        if kind in ("float", "currency", "percentage"):
            self.value = float(node.get(q("office:value"), "nan"))
        elif kind == "date":
            self.value = datetime.date.fromisoformat(node.get(q("office:date-value"), "")[:10])
        elif kind or self.text:
            self.value = node.get(q("office:string-value")) or self.text


REFERENCE = re.compile(
    r"\[(?:\$?(?:'((?:[^']|'')+)'|([^.\[\]:']+)))?\.\$?([A-Z]+)\$?(\d+)(?::(?:\$?[^.\[\]]*)?\.\$?([A-Z]+)\$?(\d+))?\]"
)


def column(letters: str) -> int:
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n - 1


class Book:
    """What is in an ODS file: book.cell("Summary", 3, 1) is B4, with value, formula, text and style."""

    def __init__(self, data: bytes) -> None:
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        root = ET.fromstring(self.zip.read("content.xml"))
        self.tables = {t.get(q("table:name"), ""): t for t in root.iter(q("table:table"))}
        self.cells: dict[str, dict[tuple[int, int], Cell]] = {name: self.read(t) for name, t in self.tables.items()}
        self.names = {
            n.get(q("table:name"), ""): n.get(q("table:cell-range-address"), "")
            for n in root.iter(q("table:named-range"))
        }
        self.styles: dict[str, ET.Element] = {}
        self.numbers: dict[str, ET.Element] = {}
        for part in ([ET.fromstring(self.zip.read("styles.xml"))] if "styles.xml" in self.zip.namelist() else []) + [
            root
        ]:
            for node in part.iter():
                if name := node.get(q("style:name")):
                    (self.styles if node.tag == q("style:style") else self.numbers)[name] = node

    @staticmethod
    def read(table: ET.Element) -> dict[tuple[int, int], Cell]:
        found: dict[tuple[int, int], Cell] = {}
        defaults: list[str] = []
        for c in table.iter(q("table:table-column")):
            defaults += [c.get(q("table:default-cell-style-name"), "")] * min(
                int(c.get(q("table:number-columns-repeated"), 1)), 200
            )
        r = 0
        for row in table.iter(q("table:table-row")):
            many, c = int(row.get(q("table:number-rows-repeated"), 1)), 0
            for node in row:
                if node.tag not in (q("table:table-cell"), q("table:covered-table-cell")):
                    continue
                wide = int(node.get(q("table:number-columns-repeated"), 1))
                if (
                    node.get(q("office:value-type"))
                    or node.get(q("table:formula"))
                    or node.find(q("text:p")) is not None
                    or node.get(q("table:content-validation-name"))
                ):
                    for i in range(min(many, 1000)):
                        for j in range(min(wide, 200)):
                            found[r + i, c + j] = Cell(node, defaults[c + j] if c + j < len(defaults) else "")
                c += wide
            r += many
        return found

    def cell(self, sheet: str, row: int, col: int) -> Cell | None:
        return self.cells.get(sheet, {}).get((row, col))

    def value(self, sheet: str, row: int, col: int) -> Any:
        found = self.cell(sheet, row, col)
        return found.value if found else None

    def records(self, sheet: str, headings: list[str]) -> list[dict[str, Cell | None]] | None:
        """The rows under a heading row, by heading. Finds the headings in any order and in any of the first ten rows."""
        cells = self.cells.get(sheet, {})
        for r in range(10):
            row = {str(c.value).strip().lower(): col for (y, col), c in sorted(cells.items(), reverse=True) if y == r}
            if all(h.lower() in row for h in headings):
                places = {h: row[h.lower()] for h in headings}
                rows = sorted(
                    {y for (y, x), c in cells.items() if y > r and x in places.values() and c.value not in (None, "")}
                )
                return [{h: cells.get((y, x)) for h, x in places.items()} for y in rows]
        return None

    def reaches(self, cell: Cell | None, sheet: str, wanted: str) -> bool:
        """Whether the cell's formula depends on the sheet named wanted, directly or through other formulas and names."""
        seen: set[tuple[str, int, int]] = set()
        todo = [(cell, sheet)]
        while todo:
            now, where = todo.pop()
            if not now or not now.formula:
                continue
            formula = now.formula
            for name, area in self.names.items():
                if re.search(rf"\b{re.escape(name)}\b", formula):
                    formula += f"[{area}]"
            for m in REFERENCE.finditer(formula):
                target = (m[1] or m[2] or where).replace("''", "'").lstrip("$")
                if target == wanted:
                    return True
                top, left = int(m[4]) - 1, column(m[3])
                bottom, right = (int(m[6]) - 1, column(m[5])) if m[5] else (top, left)
                for (r, c), other in self.cells.get(target, {}).items():
                    if top <= r <= bottom and left <= c <= right and (target, r, c) not in seen:
                        seen.add((target, r, c))
                        todo.append((other, target))
            if re.search(rf"\[\$?'?{re.escape(wanted)}'?\.\$?[A-Z]+(:|\])", formula):  # whole columns
                return True
        return False

    def look(self, cell: Cell | None) -> dict[str, Any]:
        """Bold, and how many decimals the number format shows, through the parents of the cell's style."""
        out: dict[str, Any] = {"bold": False, "decimals": None, "grouping": False}
        name, done = cell.style if cell else "", set[str]()
        have: set[str] = set()
        while name and name not in done and name in self.styles:
            done.add(name)
            node = self.styles[name]
            text = node.find(q("style:text-properties"))
            if "bold" not in have and text is not None and (weight := text.get(q("fo:font-weight"))):
                have.add("bold")
                out["bold"] = weight == "bold" or weight.isdigit() and int(weight) >= 600
            if "number" not in have and (data := node.get(q("style:data-style-name"))) in self.numbers:
                have.add("number")
                if (number := self.numbers[data].find(q("number:number"))) is not None:
                    out["decimals"] = int(number.get(q("number:decimal-places"), 0))
                    out["grouping"] = number.get(q("number:grouping")) == "true"
            name = node.get(q("style:parent-style-name"), "")
        return out

    def width(self, sheet: str, wanted: int) -> float:
        """The width of a column in centimetres."""
        at = 0
        for node in self.tables[sheet].iter(q("table:table-column")):
            at += int(node.get(q("table:number-columns-repeated"), 1))
            if at > wanted:
                style = self.styles.get(node.get(q("table:style-name"), ""))
                about = style.find(q("style:table-column-properties")) if style is not None else None
                return centimetres(about.get(q("style:column-width"))) if about is not None else -1
        return -1

    def frozen_rows(self, sheet: str) -> int:
        """How many rows at the top stay in view when somebody scrolls, and 0 if columns are fixed too."""
        config = "{urn:oasis:names:tc:opendocument:xmlns:config:1.0}"
        for entry in ET.fromstring(self.zip.read("settings.xml")).iter(f"{config}config-item-map-entry"):
            if entry.get(f"{config}name") == sheet:
                items = {i.get(f"{config}name"): i.text for i in entry.iter(f"{config}config-item")}
                if items.get("VerticalSplitMode") == "2" and items.get("HorizontalSplitMode") != "2":
                    return int(items.get("VerticalSplitPosition") or 0)
        return 0

    def lists(self) -> dict[str, list[str]]:
        """For each validity rule that is a list, the entries that it allows: typed in, or taken from a range of cells."""
        out = {}
        for node in ET.fromstring(self.zip.read("content.xml")).iter(q("table:content-validation")):
            condition = node.get(q("table:condition"), "")
            if "cell-content-is-in-list" in condition:
                out[node.get(q("table:name"), "")] = re.findall(r'"([^"]*)"', condition)
                for name, area in self.names.items():
                    if re.search(rf"\b{re.escape(name)}\b", re.sub(r'"[^"]*"', "", condition)):
                        condition += f"[{area}]"
                for m in REFERENCE.finditer(condition):
                    sheet, place = (
                        (m[1] or m[2] or "").lstrip("$"),
                        (int(m[4]) - 1, column(m[3]), int(m[6] or m[4]) - 1, column(m[5] or m[3])),
                    )
                    out[node.get(q("table:name"), "")] += [
                        str(c.value)
                        for (r, x), c in sorted(self.cells.get(sheet, {}).items())
                        if place[0] <= r <= place[2] and place[1] <= x <= place[3]
                    ]
        return out

    def charts(self, sheet: str) -> list[dict[str, Any]]:
        found = []
        for node in self.tables[sheet].iter(q("draw:object")):
            path = node.get(q("xlink:href"), "").removeprefix("./")
            if f"{path}/content.xml" not in self.zip.namelist():
                continue
            root = ET.fromstring(self.zip.read(f"{path}/content.xml"))
            chart = root.find(f".//{q('chart:chart')}")
            if chart is None:
                continue
            title, legend = chart.find(q("chart:title")), chart.find(q("chart:legend"))
            svg = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
            looks = {x.get(q("style:name")): x.find(q("style:chart-properties")) for x in root.iter(q("style:style"))}
            plot = [
                p
                for x in (chart, chart.find(q("chart:plot-area")))
                if x is not None and (p := looks.get(x.get(q("chart:style-name")))) is not None
            ]
            axes = {
                a.get(q("chart:dimension")): " ".join(
                    "".join(t.itertext()) for t in a.findall(q("chart:title"))
                ).strip()
                for a in chart.iter(q("chart:axis"))
            }
            frame = next(f for f in self.tables[sheet].iter(q("draw:frame")) if node in list(f))
            found.append(
                {
                    "across": any(p.get(q("chart:vertical")) == "true" for p in plot),
                    "percent": any(p.get(q("chart:percentage")) == "true" for p in plot),
                    "axes": axes,
                    "legend": legend.get(q("chart:legend-position"), "") if legend is not None else "",
                    "size": tuple(centimetres(frame.get(svg + k)) for k in ("width", "height")),
                    "kind": chart.get(q("chart:class"), "").partition(":")[2],
                    "title": "".join(title.itertext()).strip() if title is not None else "",
                    "series": [s.get(q("chart:values-cell-range-address"), "") for s in chart.iter(q("chart:series"))],
                }
            )
        return found


def centimetres(length: str | None) -> float:
    """A length such as 12cm or 4.7244in."""
    m = re.fullmatch(r"(-?[\d.]+)(in|cm|mm|pt)", length or "")
    return float(m[1]) * {"in": 2.54, "cm": 1, "mm": 0.1, "pt": 2.54 / 72}[m[2]] if m else -99.0


def damage_ods(path: Path, change: Any) -> None:
    """For wrong(): change gets the text of content.xml and returns another one."""
    old = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in old.infolist():
            data = old.read(item)
            if item.filename == "content.xml":
                after = change(data.decode())
                assert after.encode() != data, "the damage changed nothing"
                data = after.encode()
            z.writestr(item, data)
    path.write_bytes(out.getvalue())
