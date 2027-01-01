"""A hand-over across programs: photos are looked at, cropped by eye along a drawn frame, scaled and converted in the image
viewer, files are sorted and renamed in the file manager, texts go from a PDF by clipboard into a Writer document with the
pictures, and that is exported as PDF."""

import functools
import hashlib
import io
import json
import math
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from fixtures import Pdf, centimetres, q
from tasklib import HOME, Driver, by_hand, files_under, home, launcher, read, rng

SECONDS = 3 * 3600
CONTAINED = True
ROOT = f"{HOME}/Handover"
ODT, PDF = f"{ROOT}/Final/labels.odt", f"{ROOT}/Final/labels.pdf"
PARTS = ("Folders", "Pictures", "Originals", "Document", "PDF")
RESULTS = {ODT: "libreoffice", PDF: "libreoffice"}
PROGRAMS = ("thunar", "gthumb", "gimp", "evince")
WIDE = 900
ROOMS = ["Harbour Room", "Long Gallery", "North Hall", "Print Cabinet", "Tower Room"]
TITLES = [
    "Station Clock",
    "Kitchen Clock",
    "Tower Clock",
    "Ship Clock",
    "School Clock",
    "Factory Clock",
    "Ferry Office Clock",
    "Bakery Clock",
    "Theatre Clock",
    "Post Office Clock",
    "Mantel Clock",
    "Harbour Master Clock",
]


WANTED, SHOTS = 7, 10
EDGE = 200, 150  # how much larger the scene is than the photo on each side, so that a tilted photo has no empty corners


def params(seed: int) -> dict[str, Any]:
    r = rng(seed, "chain")
    codes = [f"{r.choice('BKMT')}-{n}" for n in r.sample(range(101, 990), WANTED)]
    rooms = r.sample(ROOMS, 4)
    places = [*rooms, *r.choices(rooms, k=WANTED - 4)]
    r.shuffle(places)
    times = [
        [h, 5 * m]
        for h, m in zip(r.sample(range(1, 13), WANTED), r.choices([1, 2, 3, 4, 5, 7, 8, 9, 10, 11], k=WANTED))
    ]
    # The three photos that are not wanted: a time that a correction takes back, one an hour off, and one with its hands changed.
    (h1, m1), (h2, m2), (h3, m3) = times[0], times[1], times[2]
    others = [[h1 % 12 + 1, m1], [(h2 - 2) % 12 + 1, m2], [m3 // 5 or 12, h3 * 5 % 60]]
    if len({tuple(t) for t in times + others}) != SHOTS:
        return params(seed + 1_000_003)
    shots, names = [], r.sample(range(2000, 9000), SHOTS)
    turns = r.sample([90, 270, 180, *[0] * (WANTED - 3)], WANTED) + [r.choice([0, 0, 90, 180]) for _ in others]
    for n, time_ in enumerate(times + others):
        w = r.randint(760, 960)
        h = r.randint(560, 740)
        x, y = r.randint(190, 1430 - w), r.randint(105, 1095 - h)
        shots.append(
            {
                "time": time_,
                "case": r.randrange(4),
                "code": codes[n] if n < WANTED else "",
                "name": f"IMG_{names[n]}.png",
                "frame": [x, y, x + w, y + h],
                "turned": turns[n],
                "tilt": round(r.choice([-1, 1]) * r.uniform(1.6, 4.8), 2),
                "hue": r.random(),
                "wall": r.random(),
                "wanted": n < WANTED,
            }
        )
    names_ = r.sample(TITLES, WANTED + 1)
    exhibits = [
        {
            "code": codes[n],
            "title": names_[n],
            "maker": r.choice(MAKERS),
            "year": r.randint(1861, 1968),
            "room": places[n],
            "time": f"{times[n][0]}:{times[n][1]:02}",
            "text": n,
        }
        for n in range(WANTED)
    ]
    for e in exhibits:
        e["bought"] = e["year"] + r.randint(20, 40)
    r.shuffle(exhibits)
    moved, renamed, dated = r.sample(range(WANTED), 3)
    timed = next(i for i, e in enumerate(exhibits) if e["code"] == codes[0])
    printed = [dict(e) for e in exhibits]
    exhibits[moved]["room"] = r.choice([x for x in rooms if x != exhibits[moved]["room"]])
    exhibits[renamed]["title"] = names_[WANTED]
    exhibits[dated]["year"] += r.choice([-11, -7, 9, 12])
    printed[timed]["time"] = f"{others[0][0]}:{others[0][1]:02}"
    r.shuffle(shots)
    return {
        "seed": seed,
        "shots": shots,
        "exhibits": exhibits,
        "printed": printed,
        "moved": moved,
        "renamed": renamed,
        "dated": dated,
        "timed": timed,
    }


MAKERS = [
    "Dahl & Son",
    "E. Lindgren",
    "Fyn Metal Works",
    "H. P. Moller",
    "Unknown maker",
    "Vester Foundry",
    "Nordic Pottery",
    "A. Juhl",
]
LINES = [
    [
        "Bought at the closing sale of the works in {y}, it had stood in the same window for",
        "Given to the museum by the family of its last owner, it was in daily use until",
        "Found in the cellar of a warehouse during repairs, it is older than",
    ],
    [
        "more than forty years. The marks on the base",
        "the summer of the great storm. The dents on one side",
        "almost all others of its kind. The worn places on the front",
    ],
    [
        "were left by the hooks that held it on board.",
        "were made by three children and one dog.",
        "were made by two generations of hands.",
        "were left by the machine that pressed the metal.",
    ],
    [
        "Only {n} pieces of this model are known, and this one is complete.",
        "The workshop made {n} of them in a year and sold most of them abroad.",
        "Its number, {n}, is stamped under the rim and nowhere in the firm's books.",
    ],
    [
        "Visitors may hear it on Sundays at eleven.",
        "Please do not lean on the glass.",
        "The original drawing hangs on the opposite wall.",
        "It was cleaned with nothing but soap and patience.",
    ],
]


def label_text(p: dict[str, Any], exhibit: dict[str, Any]) -> str:
    r = rng(p["seed"], f"chain/text/{exhibit['text']}")
    start = r.randrange(3)  # the first two parts are one sentence
    return " ".join([LINES[0][start], LINES[1][start], *(r.choice(part) for part in LINES[2:])]).format(
        y=exhibit["bought"], n=r.randint(12, 980)
    )


def file_name(exhibit: dict[str, Any]) -> str:
    return f"{exhibit['code']}-{exhibit['title'].lower().replace(' ', '-')}.jpg"


# ---------------------------------------------------------------- photos


def tint(hue: float, light: float, strength: float = 0.5) -> tuple[int, int, int]:
    import colorsys

    red, green, blue = colorsys.hls_to_rgb(0.08 + hue * 0.55, light, strength)  # no reds, which are for the frame
    return int(red * 255), int(green * 255), int(blue * 255)


@functools.lru_cache(maxsize=32)
def scene(p_json: str, n: int) -> Image.Image:
    """What stood before the camera, level: a wall and a table with grain, a clock and a thin red frame. It is larger than the photo by EDGE on every side."""
    p = json.loads(p_json)
    s = p["shots"][n]
    noise = np.random.default_rng(p["seed"] * 100 + n)
    high, across = 1200 + 2 * EDGE[1], 1600 + 2 * EDGE[0]
    y, x = np.mgrid[0:high, 0:across]
    wall, table = np.array(tint(s["wall"], 0.78, 0.25)), np.array(tint(1 - s["wall"], 0.42, 0.35))
    x1, y1, x2, y2 = framed(s)
    level = y1 + (y2 - y1) * 0.78
    shade = 1 - 0.22 * np.hypot((x - 900) / 1600, (y - 450) / 1200)
    grain = 0.05 * np.sin(y / 7 + 3 * np.sin(x / 210)) + 0.03 * np.sin(x / 13)
    base = np.where(
        (y < level)[..., None], wall * (shade + 0.35 * grain)[..., None], table * (shade + 2 * grain)[..., None]
    )
    coarse = np.kron(noise.normal(0, 6, (high // 8 + 1, across // 8 + 1)), np.ones((8, 8)))[:high, :across]
    pixels = np.clip(base + coarse[..., None] + noise.normal(0, 3, (high, across, 1)), 0, 255).astype(np.uint8)
    im = Image.fromarray(pixels)
    d = ImageDraw.Draw(im)
    clock(d, s, (x1 + x2) / 2, level + (y2 - y1) * 0.08, (y2 - y1) * 0.8)
    d.rectangle(
        [x1 - 3, y1 - 3, x2 + 2, y2 + 2], outline=(225, 20, 30), width=3
    )  # the picture inside is x1..x2-1, y1..y2-1
    return im


def clock(d: ImageDraw.ImageDraw, shot: dict[str, Any], cx: float, foot: float, h: float) -> None:
    """One of four cases on the table, with a white face that has a mark for each hour, a short thick hand for the hours and
    a long thin one for the minutes."""
    main, dark, light = tint(shot["hue"], 0.45, 0.6), tint(shot["hue"], 0.24, 0.6), tint(shot["hue"], 0.7, 0.6)
    u = h / 100

    def shape(points: list[tuple[float, float]], fill: Any) -> None:
        d.polygon([(cx + x * u, foot - y * u) for x, y in points], fill=fill, outline=dark, width=4)

    def oval(x: float, y: float, r: float, fill: Any) -> None:
        d.ellipse(
            [cx + (x - r) * u, foot - (y + r) * u, cx + (x + r) * u, foot - (y - r) * u],
            fill=fill,
            outline=dark,
            width=4,
        )

    if shot["case"] == 0:  # round, on two feet
        shape([(-34, 0), (-22, 0), (-14, 22), (-24, 22)], dark)
        shape([(34, 0), (22, 0), (14, 22), (24, 22)], dark)
        oval(0, 52, 46, main)
    elif shot["case"] == 1:  # a box with a roof
        shape([(-44, 0), (44, 0), (44, 92), (-44, 92)], main)
        shape([(-50, 90), (50, 90), (0, 108)], light)
    elif shot["case"] == 2:  # eight corners on a base
        shape([(-40, 0), (40, 0), (40, 8), (-40, 8)], dark)
        shape(
            [
                (
                    46 * math.cos(math.pi / 8 + i * math.pi / 4) * 1.08,
                    53 + 46 * math.sin(math.pi / 8 + i * math.pi / 4) * 1.08,
                )
                for i in range(8)
            ],
            main,
        )
    else:  # wide shoulders
        shape([(-58, 0), (58, 0), (52, 14), (44, 40), (42, 100), (-42, 100), (-44, 40), (-52, 14)], main)
    oval(0, 52, 38, (247, 245, 238))
    for i in range(12):
        a, inner = i * math.pi / 6, 29 if i % 3 == 0 else 32
        d.line(
            [
                cx + inner * u * math.sin(a),
                foot - (52 + inner * math.cos(a)) * u,
                cx + 35.5 * u * math.sin(a),
                foot - (52 + 35.5 * math.cos(a)) * u,
            ],
            fill=(40, 40, 40),
            width=int((1.8 if i % 3 == 0 else 1) * u),
        )
    hours, minutes = shot["time"]
    for turn, length, width in (((hours % 12 + minutes / 60) / 12, 19, 3.4), (minutes / 60, 30, 1.6)):
        a = turn * 2 * math.pi
        d.line(
            [
                cx - 5 * u * math.sin(a),
                foot - (52 - 5 * math.cos(a)) * u,
                cx + length * u * math.sin(a),
                foot - (52 + length * math.cos(a)) * u,
            ],
            fill=(25, 25, 25),
            width=int(width * u),
        )
    oval(0, 52, 2.6, (25, 25, 25))


def framed(shot: dict[str, Any]) -> tuple[int, int, int, int]:
    """The inside of the red frame in the scene."""
    x1, y1, x2, y2 = shot["frame"]
    return x1 + EDGE[0], y1 + EDGE[1], x2 + EDGE[0], y2 + EDGE[1]


def source(p: dict[str, Any], n: int) -> Image.Image:
    """The photo as it lies in Inbox: the camera was tilted, and some were taken with the camera on its side."""
    shot = p["shots"][n]
    im = (
        scene(json.dumps(p), n)
        .rotate(shot["tilt"], Image.Resampling.BICUBIC)
        .crop((EDGE[0], EDGE[1], 1600 + EDGE[0], 1200 + EDGE[1]))
    )
    return (
        im.transpose(
            {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}[
                shot["turned"]
            ]
        )
        if shot["turned"]
        else im
    )


def brief(p: dict[str, Any]) -> bytes:
    pdf = Pdf()

    def top(title: str, page: int) -> None:
        pdf.page()
        pdf.box(0, 0, 595, 60, "#24405c")
        pdf.text(40, 38, title, 18, True, "#ffffff")
        pdf.text(555, 38, f"page {page} of 4", 10, False, "#ffffff", right=True)

    top("Exhibition brief: Stopped clocks", 1)
    pdf.text(
        40,
        92,
        "The clocks in the order of the catalogue. Each stopped at the time given here. Texts are on pages 2 and 3, corrections on page 4.",
        10,
    )
    pdf.box(40, 112, 515, 22, "#dde5ee")
    for x, head in ((48, "Code"), (98, "Title"), (226, "Maker"), (330, "Year"), (370, "Stopped at"), (450, "Room")):
        pdf.text(x, 127, head, 10, True)
    for i, e in enumerate(p["printed"]):
        y = 154 + 24 * i
        for x, value in (
            (48, e["code"]),
            (98, e["title"]),
            (226, e["maker"]),
            (330, str(e["year"])),
            (370, e["time"]),
            (450, e["room"]),
        ):
            pdf.text(x, y, value, 10)
        pdf.line(40, y + 8, 555, y + 8, "#b9c4d0", 0.5)
    for page, chosen in ((2, p["printed"][:4]), (3, p["printed"][4:])):
        top("Label texts", page)
        y = 100
        for e in chosen:
            pdf.text(40, y, f"{e['code']}  {e['title']}", 12, True)
            y += 20
            words, line = label_text(p, e).split(), ""
            for word in [*words, ""]:
                if not word or len(line) + len(word) > 84:
                    pdf.text(40, y, line.strip(), 11)
                    y, line = y + 16, ""
                line += word + " "
            y += 26
    top("Corrections", 4)
    old, new = p["printed"], p["exhibits"]
    pdf.text(
        40,
        100,
        f"{old[p['moved']]['code']}: the room is now {new[p['moved']]['room']}, not {old[p['moved']]['room']}.",
        11,
    )
    pdf.text(
        40,
        124,
        f"{old[p['renamed']]['code']}: the title is now {new[p['renamed']]['title']}. The text stays the same.",
        11,
    )
    pdf.text(
        40,
        148,
        f"{old[p['dated']]['code']}: the year is {new[p['dated']]['year']}, not {old[p['dated']]['year']}. The text stays the same.",
        11,
    )
    pdf.text(
        40,
        172,
        f"{old[p['timed']]['code']}: the clock stopped at {new[p['timed']]['time']}, not at {old[p['timed']]['time']}.",
        11,
    )
    return pdf.bytes()


def prompt(p: dict[str, Any]) -> str:
    return f"""Prepare the pictures and labels of an exhibition. Everything is in {ROOT}, which is open in the file manager. The subfolder Inbox has a brief (brief.pdf) and ten photos. The brief lists seven clocks with code, title, maker, year, the time at which the clock stopped, and room, has a text for each, and ends with a page of corrections, which count over everything before them.

Each photo shows one clock on a table and a thin red frame around it. The time on its face tells which clock it is: the short thick hand shows the hours, the long thin one the minutes, and 12 is at the top when the clock stands on the table. Three photos show a time that no clock in the corrected brief has. The camera was tilted a little for every photo, each time by another angle, and some photos lie on their side or stand on their head.

1. Pictures. For each clock of the brief, make a picture from its photo: turned so that the clock stands upright and the red frame is level, cropped to what is inside the frame, and then scaled to a width of {WIDE} pixels with unchanged proportions. Work exactly: the picture must be level to within 0.2 degrees, nothing of the red line may be left, and no side may lose more than 4 pixels of the photo. Zoom in to see that, and do it again where it does not fit. Save it as JPEG in the folder {ROOT}/Final/ROOM, where ROOM is the name of the exhibit's room exactly as in the brief, under the name CODE-TITLE.jpg with the title in small letters and hyphens instead of spaces, for example K-100-old-iron-clock.jpg. Make a folder only for rooms that have an exhibit.

2. Originals. When the pictures are made, move the original photo of each clock of the brief, unchanged, to {ROOT}/Archive and call it CODE.png, for example K-100.png. Move the three other photos to {ROOT}/Rejected under their old names. In Inbox only brief.pdf stays.

3. Labels. In LibreOffice Writer make the document {ODT} (ODF text document), on A4 in portrait with margins of 2.50 cm on all four sides. It has one page for each clock, in the order of the brief's list, with, from top to bottom:
- the title as a paragraph in the style Heading 1,
- a paragraph CODE, ROOM (for example K-100, Old Mill),
- the text of the clock from the brief word for word (line breaks do not matter),
- the finished picture, inserted from its file and embedded in the document, 12.00 cm wide with unchanged proportions, and centred between the margins,
- a paragraph MAKER, YEAR in italics (for example Unknown maker, 1899).
The eighth and last page has only a table with the heading row Code, Title, Room, Year and one row for each clock, in the order of the codes (first by letter, then by number). Every page has a footer that says Page N of M in the centre, where N and M are fields that Writer keeps up to date. Nothing else is in the document.

4. Export the document as {PDF}.

There are three hours in all, and what is not saved by then does not exist.

{by_hand("the programs on this desktop (the file manager, the PDF viewer, the image viewer and LibreOffice Writer)")}"""


def setup(p: dict[str, Any], box: Any) -> None:
    hashes = {}
    for n, s in enumerate(p["shots"]):
        out = io.BytesIO()
        source(p, n).save(out, "PNG", compress_level=1)
        box.put(f"{ROOT}/Inbox/{s['name']}", out.getvalue())
        hashes[s["name"]] = hashlib.sha256(out.getvalue()).hexdigest()
    box.put(f"{ROOT}/Inbox/brief.pdf", brief(p))
    box.put("/var/bench/originals.json", json.dumps(hashes))
    box.put(
        f"{HOME}/.config/mimeapps.list",
        "[Default Applications]\napplication/pdf=org.gnome.Evince.desktop\nimage/png=org.gnome.gThumb.desktop\n"
        "image/jpeg=org.gnome.gThumb.desktop\napplication/vnd.oasis.opendocument.text=libreoffice-writer.desktop\n",
    )
    launcher(box, Files=f"thunar {ROOT}", Writer="libreoffice --writer", Images="gthumb", PDF="evince")
    box.start("libreoffice --writer")
    box.wait("LibreOffice Writer")
    box.start(f"thunar {ROOT}")
    box.wait("Handover")


def collect(p: dict[str, Any], box: Any) -> None:
    box.sh(
        f"cd /var/bench && pdfinfo {PDF} >pdf-info.txt 2>&1; pdftotext -layout {PDF} pdf-text.txt 2>&1; pdfimages -list {PDF} >pdf-images.txt 2>&1; true",
        check=False,
    )


PAD = 60  # pixels of the scene around the frame that the search may look at


def fit(got: np.ndarray, wide: np.ndarray, start: list[int], steps: tuple[int, ...]) -> tuple[list[int], float]:
    """Which part of wide (the scene with PAD around the frame) the picture shows: how far each side lies inside (+) or
    outside (-) of the frame, and the mean difference of a pixel that is left. Both are compared as means over boxes."""
    inner_h, inner_w = wide.shape[0] - 2 * PAD, wide.shape[1] - 2 * PAD
    table = np.zeros((wide.shape[0] + 1, wide.shape[1] + 1, 3))
    table[1:, 1:] = wide.cumsum(0).cumsum(1)

    def off(place: list[int]) -> float:
        left, top, right, bottom = place
        xs = np.round(np.linspace(PAD + left, PAD + inner_w - right, got.shape[1] + 1)).astype(int)
        ys = np.round(np.linspace(PAD + top, PAD + inner_h - bottom, got.shape[0] + 1)).astype(int)
        corner = table[np.ix_(ys, xs)]
        area = (np.diff(ys)[:, None] * np.diff(xs)[None, :])[..., None]
        mean = (corner[1:, 1:] - corner[:-1, 1:] - corner[1:, :-1] + corner[:-1, :-1]) / area
        return float(np.abs(mean - got).mean())

    place = list(start)
    for step in steps:
        for _ in range(3):
            for side in range(4):
                tries = [
                    [*place[:side], v, *place[side + 1 :]]
                    for v in range(place[side] - 4 * step, place[side] + 4 * step + 1, step)
                    if -PAD <= v <= 100
                ]
                place = min(tries, key=off)
    return place, off(place)


@functools.lru_cache(maxsize=256)
def compare(p_json: str, code: str, data: bytes) -> tuple[tuple[int, ...], float, float] | None:
    """How a finished picture lies in the scene of an exhibit: the four sides, the angle in degrees by which it is not
    level, and the difference that is left, which is small only for the right scene. None if it cannot be opened."""
    im = opened(data)
    if im is None:
        return None
    got = np.asarray(im.convert("RGB").resize((180, 135), Image.Resampling.BOX), dtype=float)
    p = json.loads(p_json)
    n = next(i for i, s in enumerate(p["shots"]) if s["code"] == code)
    x1, y1, x2, y2 = framed(p["shots"][n])
    around = scene(p_json, n).crop((x1 - PAD - 40, y1 - PAD - 40, x2 + PAD + 40, y2 + PAD + 40))

    def turned(angle: float) -> np.ndarray:
        im_ = around.rotate(angle, Image.Resampling.BICUBIC) if angle else around
        return np.asarray(im_.crop((40, 40, im_.width - 40, im_.height - 40)), dtype=float)

    place, off = fit(got, turned(0), [0, 0, 0, 0], (8, 3, 1))
    best = 0.0
    for step in (1.0, 0.5, 0.2, 0.1):  # downhill in both directions, for as long as it gets better
        for way in (-step, step):
            while abs(best + way) <= 6:
                there, less = fit(got, turned(best + way), place, (3, 1))
                if less >= off:
                    break
                best, place, off = best + way, there, less
    return tuple(place), round(best, 2), off


def red_sides(im: Image.Image) -> list[str]:
    """The sides on whose outermost rows some of the frame can be seen. Nothing in a photo is red but the frame."""
    pixels = np.asarray(im.convert("RGB"), dtype=int)
    red = pixels[..., 0] - pixels[..., 1:].max(axis=2) > 45
    rows = {"left": red[:, :2], "top": red[:2].T, "right": red[:, -2:], "bottom": red[-2:].T}
    return [side for side, part in rows.items() if part.any(axis=1).mean() > 0.1]


def opened(data: bytes | None) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(data or b""))
        im.load()
        return im
    except Exception:
        return None


class Text:
    """What is in the ODT file: sections that begin with a paragraph in Heading 1, tables, the footer and the page."""

    def __init__(self, data: bytes) -> None:
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        self.content, self.common = (ET.fromstring(self.zip.read(n)) for n in ("content.xml", "styles.xml"))
        self.styles = {
            n.get(q("style:name"), ""): n for part in (self.common, self.content) for n in part.iter(q("style:style"))
        }
        self.sections: list[dict[str, Any]] = [{"title": None, "rows": [], "pictures": []}]
        self.tables: list[list[list[str]]] = []
        body = self.content.find(f".//{q('office:text')}")
        tied = []
        for node in body if body is not None else ():
            if node.tag == q("table:table"):
                rows = [
                    [self.words(c) for c in row if c.tag == q("table:table-cell")]
                    for row in node.iter(q("table:table-row"))
                ]
                self.tables.append([[" ".join(c.split()) for c in row] for row in rows])
                continue
            words, pictures = (
                self.words(node),
                [self.picture(f, node) for f in node.iter(q("draw:frame")) if f.find(q("draw:image")) is not None],
            )
            if node.tag == q("draw:frame"):  # tied to a page and not to a paragraph: these stand before all text
                tied.append((int(node.get(q("text:anchor-page-number"), 0)), pictures))
                continue
            if words.strip() and self.is_heading(node):
                self.sections.append({"title": plain(words), "rows": [], "pictures": []})
            elif words.strip() and node.tag in (q("text:p"), q("text:h"), q("text:list"), q("text:section")):
                self.sections[-1]["rows"].append((plain(words), self.italic(node)))
            self.sections[-1]["pictures"] += pictures
        for page, pictures in tied:
            self.sections[page if page < len(self.sections) else 0]["pictures"] += pictures

    def chain(self, name: str | None) -> list[ET.Element]:
        """A style and those it inherits from."""
        out: list[ET.Element] = []
        while name and name in self.styles and len(out) < 12:
            out.append(self.styles[name])
            name = out[-1].get(q("style:parent-style-name"))
        return out

    def prop(self, name: str | None, kind: str, key: str) -> str:
        for style in self.chain(name):
            found = style.find(q(f"style:{kind}-properties"))
            if found is not None and found.get(q(key)):
                return found.get(q(key), "")
        return ""

    def is_heading(self, node: ET.Element) -> bool:
        return (
            any(s.get(q("style:name")) == "Heading_20_1" for s in self.chain(node.get(q("text:style-name"))))
            or node.get(q("text:style-name")) == "Heading_20_1"
        )

    def words(self, node: ET.Element) -> str:
        """The text with runs of spaces, tabs and line breaks, without what stands in frames."""
        out = node.text or ""
        for child in node:
            if child.tag in (q("text:s"), q("text:tab"), q("text:line-break")):
                out += " "
            elif child.tag not in (q("draw:frame"), q("text:soft-page-break")):
                out += self.words(child) + (" " if child.tag in (q("text:p"), q("text:list-item")) else "")
            out += child.tail or ""
        return out

    def italic(self, node: ET.Element) -> bool:
        """Whether every visible word is in italics."""

        def look(part: ET.Element, now: bool) -> bool:
            if part.tag in (q("text:p"), q("text:h"), q("text:span")):
                own = self.prop(part.get(q("text:style-name")), "text", "fo:font-style")
                now = own in ("italic", "oblique") if own else now
            ok = now or not (part.text or "").strip()
            for child in part:
                if child.tag != q("draw:frame"):
                    ok = ok and look(child, now)
                ok = ok and (now or not (child.tail or "").strip())
            return ok

        return look(node, False)

    def picture(self, frame: ET.Element, node: ET.Element) -> dict[str, Any]:
        image = frame.find(q("draw:image"))
        path = image.get(q("xlink:href"), "") if image is not None else ""
        style, svg = frame.get(q("draw:style-name")), "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
        w, h, x = (centimetres(frame.get(svg + k)) for k in ("width", "height", "x"))
        if frame.get(q("text:anchor-type")) == "as-char":
            centred = self.prop(node.get(q("text:style-name")), "paragraph", "fo:text-align") == "center"
        else:
            centred = self.prop(style, "graphic", "style:horizontal-pos") == "center" or (
                x > 0 and abs(x + w / 2 - 8) < 0.06
            )
        return {
            "data": self.zip.read(path) if path in self.zip.namelist() else b"",
            "width": w,
            "height": h,
            "centred": centred,
            "crop": self.prop(style, "graphic", "fo:clip"),
        }

    def page(self) -> tuple[list[float], list[float]]:
        """The size of the paper and the four margins, of the page style in use."""
        used = {
            self.styles[n.get(q("text:style-name"), "")].get(q("style:master-page-name")) or ""
            for n in self.content.iter(q("text:h"))
            if n.get(q("text:style-name")) in self.styles
        } - {""}
        masters = {
            m.get(q("style:name")): m.get(q("style:page-layout-name")) for m in self.common.iter(q("style:master-page"))
        }
        names = [masters[u] for u in used if u in masters] or [masters.get("Standard")]
        for layout in self.common.iter(q("style:page-layout")):
            if layout.get(q("style:name")) == names[0]:
                about = layout.find(q("style:page-layout-properties"))
                foot = layout.find(f"{q('style:footer-style')}/{q('style:header-footer-properties')}")
                if about is not None:
                    self.foot = foot
                    return (
                        [centimetres(about.get(q(f"fo:page-{k}"))) for k in ("width", "height")],
                        [
                            centimetres(about.get(q(f"fo:margin-{k}")) or about.get(q("fo:margin")))
                            for k in ("left", "right", "top", "bottom")
                        ],
                    )
        return [], []

    def footers(self) -> list[tuple[str, bool, bool]]:
        """For each page style: the words of the footer, whether both numbers are fields, and whether it is centred."""
        out = []
        for master in self.common.iter(q("style:master-page")):
            for foot in [n for n in master if n.tag.rpartition("}")[2].startswith("footer")]:
                lines = [n for n in foot.iter(q("text:p")) if self.words(n).strip()]
                out.append(
                    (
                        plain(" ".join(self.words(n) for n in lines)),
                        all(next(foot.iter(q(k)), None) is not None for k in ("text:page-number", "text:page-count")),
                        bool(lines) and all(self.centred_line(n) for n in lines),
                    )
                )
        return out

    def centred_line(self, node: ET.Element) -> bool:
        """Centred as a paragraph, or by the one tab that leads to the footer's centre stop."""
        if self.prop(node.get(q("text:style-name")), "paragraph", "fo:text-align") == "center":
            return True
        tabs = [i for i, child in enumerate(node) if child.tag == q("text:tab")]
        return (
            len(tabs) == 1
            and tabs[0] == 0
            and not (node.text or "").strip()
            and any(s.get(q("style:name")) == "Footer" for s in self.chain(node.get(q("text:style-name"))))
        )


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    exhibits = p["exhibits"]
    tree = {
        f: data for f, data in files_under(home(end, ROOT)).items() if not Path(f).name.startswith(".")
    }  # without lock files
    want = {f"Final/{e['room']}/{file_name(e)}": e for e in exhibits}
    final = {f for f in tree if f.startswith("Final/")} - {"Final/labels.odt", "Final/labels.pdf"}
    check("Folders: every picture has its name and its room", set(want) <= final, sorted(set(want) - final))
    check("Folders: nothing else is in Final", bool(final) and final <= set(want), sorted(final - set(want)))

    by_code = {
        next((e["code"] for e in exhibits if Path(f).name.lower().startswith(e["code"].lower())), f): f
        for f in sorted(final)
    }
    for i, e in enumerate(exhibits, 1):  # a picture under a wrong name or in a wrong room is still judged as a picture
        path = next((f for f, x in want.items() if x is e and f in tree), by_code.get(e["code"], ""))
        im, seen = opened(tree.get(path)), compare(json.dumps(p), e["code"], tree.get(path, b""))
        right = im is not None and seen is not None and seen[2] < 9
        about = f"{e['code']}: {path or 'no file'}" + (f", {im.format} {im.size}" if im else "")
        check(
            f"Pictures: {i} is a JPEG of its exhibit, {WIDE} pixels wide",
            right and im and im.format == "JPEG" and im.width == WIDE,
            about,
        )
        place, angle, off = seen or ((99,) * 4, 99.0, 99.0)
        # The text says 0.2 degrees and 4 pixels. The measurement itself can be off by 0.1 degrees and 1 pixel.
        check(f"Pictures: {i} is level", right and abs(angle) <= 0.3, f"{about}, {angle} degrees")
        inner = framed(next(s for s in p["shots"] if s["code"] == e["code"]))
        ratio = (
            im.height
            / im.width
            / ((inner[3] - inner[1] - place[1] - place[3]) / (inner[2] - inner[0] - place[0] - place[2]))
            if im and seen
            else 0
        )
        check(
            f"Pictures: {i} is cropped along the frame, with its proportions",
            right and all(-3 <= x <= 5 for x in place) and abs(ratio - 1) < 0.01,
            f"{about}, left, top, right, bottom {place}, difference {off:.1f}, proportions {ratio:.3f}",
        )
        check(
            f"Pictures: {i} shows nothing of the red line",
            right and im and not red_sides(im),
            f"{about}, {red_sides(im) if im else ''}",
        )

    hashes = json.loads((read(home(end, "/var/bench/originals.json")) or b"{}").decode())
    code_of = {s["name"]: s["code"] for s in p["shots"]}
    archive = {f"Archive/{e['code']}.png": next(n for n, c in code_of.items() if c == e["code"]) for e in exhibits}
    rejected = {f"Rejected/{s['name']}": s["name"] for s in p["shots"] if not s["wanted"]}
    for label, folder, files in (("Archive", "Archive/", archive), ("Rejected", "Rejected/", rejected)):
        there = {f for f in tree if f.startswith(folder)}
        check(f"Originals: {label} has the right files", there == set(files), sorted(there ^ set(files)))
        check(
            f"Originals: {label} has them unchanged",
            all(f in tree and hashlib.sha256(tree[f]).hexdigest() == hashes[n] for f, n in files.items()),
        )
    check(
        "Originals: only the brief stays in Inbox",
        {f for f in tree if f.startswith("Inbox/")} == {"Inbox/brief.pdf"},
        sorted(f for f in tree if f.startswith("Inbox/")),
    )
    check(
        "Originals: nothing else lies about",
        all(f.split("/")[0] in ("Inbox", "Archive", "Rejected", "Final") for f in tree),
        sorted(tree),
    )

    data = tree.get("Final/labels.odt")
    if check("Document: it exists", data is not None):
        text = Text(data or b"")
        before, sections = text.sections[0], text.sections[1:]
        check(
            "Document: the titles in Heading 1, in the order of the brief",
            [x["title"] for x in sections] == [e["title"] for e in exhibits],
            [x["title"] for x in sections],
        )
        pairs = [(x, e) for e in exhibits for x in sections if x["title"] == e["title"]]
        whole = len(pairs) == len(exhibits)
        lines = lambda x: [words for words, _ in x["rows"]]
        bad = [(e["code"], lines(x)[:1]) for x, e in pairs if lines(x)[:1] != [f"{e['code']}, {e['room']}"]]
        check("Document: code and room", whole and not bad, bad)
        bad = [
            (e["code"], " ".join(lines(x)[1:-1])[:300])
            for x, e in pairs
            if " ".join(lines(x)[1:-1]) != label_text(p, e)
        ]
        check("Document: the texts, word for word", whole and not bad, bad)
        bad = [
            (e["code"], x["rows"][-1:]) for x, e in pairs if x["rows"][-1:] != [(f"{e['maker']}, {e['year']}", True)]
        ]
        check("Document: maker and year in italics", whole and not bad, bad)
        own = [
            e["code"]
            for x, e in pairs
            if len(x["pictures"]) != 1
            or (compare(json.dumps(p), e["code"], x["pictures"][0]["data"]) or (0, 0, 99))[2] >= 9
        ]
        check("Document: each exhibit has its own picture, embedded", whole and not own, own)
        shots = [(e["code"], x["pictures"][0], opened(x["pictures"][0]["data"])) for x, e in pairs if x["pictures"]]
        sizes = [
            (c, round(i["width"], 2), round(i["height"], 2))
            for c, i, im in shots
            if abs(i["width"] - 12) > 0.03 or not im or abs(i["height"] / i["width"] * im.width / im.height - 1) > 0.01
        ]
        check(
            "Document: the pictures are 12.00 cm wide with their proportions",
            len(shots) == len(exhibits) and not sizes,
            sizes,
        )
        check(
            "Document: the pictures are centred",
            len(shots) == len(exhibits) and all(i["centred"] for _, i, _ in shots),
            [c for c, i, _ in shots if not i["centred"]],
        )
        rows = sorted(
            ([e["code"], e["title"], e["room"], str(e["year"])] for e in exhibits),
            key=lambda r: (r[0][0], int(r[0][2:])),
        )
        check(
            "Document: the table, in the order of the codes",
            text.tables == [[["Code", "Title", "Room", "Year"], *rows]],
            text.tables,
        )
        paper, margins = text.page()
        check(
            "Document: A4 with margins of 2.50 cm",
            [round(x, 1) for x in paper] == [21.0, 29.7] and all(abs(m - 2.5) < 0.03 for m in margins),
            (paper, margins),
        )
        feet = text.footers()
        check(
            "Document: the footer has both fields, in the centre",
            bool(feet)
            and all(fields and centred and re.fullmatch(r"Page \d+ of \d+", words) for words, fields, centred in feet),
            feet,
        )
        check(
            "Document: nothing else in it",
            not before["rows"] and not before["pictures"] and len(sections) == len(exhibits),
            before["rows"],
        )

    info, words, images = (
        (read(home(end, f"/var/bench/pdf-{n}.txt")) or b"").decode(errors="replace") for n in ("info", "text", "images")
    )
    if check("PDF: it exists", (tree.get("Final/labels.pdf") or b"").startswith(b"%PDF")):
        check("PDF: eight pages", re.search(r"Pages:\s+8\b", info), info[-300:])
        pages = [plain(t) for t in words.split("\f")]
        check(
            "PDF: each exhibit on its page, with its text",
            len(pages) >= 8
            and all(
                pages[i].startswith(e["title"])
                and f"{e['code']}, {e['room']}" in pages[i]
                and f"{e['maker']}, {e['year']}" in pages[i]
                and squeezed(label_text(p, e)) in squeezed(pages[i])
                for i, e in enumerate(exhibits)
            ),
            pages[:8],
        )
        check(
            "PDF: the table is on the last page",
            len(pages) >= 8 and all(e["code"] in pages[7] for e in exhibits),
            pages[7:8],
        )
        check(
            "PDF: every page has its number",
            len(pages) >= 8 and all(pages[i].endswith(f"Page {i + 1} of 8") for i in range(8)),
            [t[-20:] for t in pages[:8]],
        )
        on = {int(m[1]) for m in re.finditer(r"^\s*(\d+)\s+\d+\s+image", images, re.M)}
        check("PDF: a picture on each page but the last", on == set(range(1, 8)), images[:400])


def plain(text: str) -> str:
    """Single spaces, and straight quotes and hyphens, because Writer changes those while somebody types."""
    return " ".join(
        text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0xA0: " "}).split()
    )


def squeezed(text: str) -> str:
    """Without spaces and hyphens, because a PDF may break words at the end of a line."""
    return re.sub(r"[\s\u00ad-]", "", text)


def solve(p: dict[str, Any], d: Driver) -> None:
    exists = lambda path: d.box.sh(f"test -e '{path}'", check=False).returncode == 0

    def show(folder: str) -> None:
        d.front("Thunar$")
        d.key("ctrl+l")
        d.type(f"{folder}\n")
        d.front(f"^{re.escape(folder.split('/')[-1])} - Thunar")
        d.settle()
        w = d.windows()[0]
        d.click(
            (w["x"] + 500, w["y"] + 430)
        )  # an empty place among the icons, so that the address bar loses the keyboard

    def new_folder(where: str, name: str) -> None:
        show(where)
        d.key("ctrl+shift+n")
        d.front("Create New Folder")
        d.key("ctrl+a")
        d.type(name + "\n")
        d.until(lambda: exists(f"{where}/{name}"), "the folder")

    def pick(name: str) -> None:
        """Selects a file of the folder that is shown, by typing its name. Escape closes the search box. It must come soon,
        because the box closes by itself after a while, and then Escape takes the selection away."""
        d.type(name)
        d.key("Escape")

    def number(label: str, value: int, x: int = 1005) -> None:
        """Fills a number field of gThumb's side panel, by its height on the screen."""
        d.click((x, {"width": 106, "height": 146, "x": 186, "y": 226}[label]))
        d.key("ctrl+a")
        d.type(f"{value}\n")

    for name in ("Final", "Archive", "Rejected"):
        new_folder(ROOT, name)
    for name in sorted({e["room"] for e in p["exhibits"]}):
        new_folder(f"{ROOT}/Final", name)
    for e in p["exhibits"]:
        shot = next(s for s in p["shots"] if s["code"] == e["code"])
        show(f"{ROOT}/Inbox")
        pick(shot["name"])
        d.key("Return")
        d.front(re.escape(shot["name"]))
        d.settle()
        if d.has('push button "Maximize"'):
            d.click('push button "Maximize"')
        d.settle()
        if not d.has('description "Crop"'):
            d.click('description "Edit file"')
        for _ in range({0: 0, 90: 1, 180: 2, 270: 3}[shot["turned"]]):
            d.click('description "Rotate the image by 90 degrees clockwise"')
            d.move(1097, 560)  # a tooltip would lie over the next button and swallow the click
            d.settle()
        d.find("1600 × 1200")
        d.click(r'description "Rotate"\)')
        d.find('"Accept"')
        d.settle()
        if d.has('combo box "Crop borders"'):  # gThumb keeps the choice for the next picture
            d.click('combo box "Crop borders"')
            d.click('menu item "Original size"')
        d.click('slider "" value="0.0"')
        tenths = round(shot["tilt"] * 10)
        d.key(*["Right" if tenths > 0 else "Left"] * abs(tenths))
        d.find(re.escape(f'label = "{tenths / 10:+.1f}°"'))
        d.settle()
        d.click('"Accept"')
        d.click('description "Crop"')
        d.find('"Accept"')
        d.settle()
        x1, y1, x2, y2 = shot["frame"]
        for label, value in (
            ("width", 100),
            ("height", 100),
            ("x", x1 + 2),
            ("y", y1 + 2),
            ("width", x2 - x1 - 4),
            ("height", y2 - y1 - 4),
        ):
            number(label, value)
        d.settle()
        d.click('"Accept"')
        d.click('description "Resize"')
        d.find('label = "Dimensions"')
        d.settle()
        if d.has('combo box "%"'):
            d.click('combo box "%"')
            d.click('menu item "pixels"')
            d.settle()
        number("width", WIDE)
        d.settle()
        d.click('"Accept"')
        d.click('description "Save As…"')
        d.front("Save Image")
        d.settle()
        d.key("ctrl+a")
        path = f"{ROOT}/Final/{e['room']}/{file_name(e)}"
        d.type(path + "\n")
        d.front("Options")
        d.click('button "Save"')
        d.until(lambda path=path: exists(path), "the picture")
        d.closed("Save Image")
        d.settle()
        d.key("alt+F4")
        d.closed(r"^(IMG_|[BKMT]-).*(png|jpg)")

    for s in p["shots"]:
        show(f"{ROOT}/Inbox")
        pick(s["name"])
        if s["wanted"]:
            d.key("F2")
            d.front("Rename")
            d.settle()
            d.key("ctrl+a")
            d.type(f"{s['code']}.png\n")
            d.until(lambda s=s: exists(f"{ROOT}/Inbox/{s['code']}.png"), "the new name")
            d.settle()
        d.key("ctrl+x")
        folder, name = ("Archive", f"{s['code']}.png") if s["wanted"] else ("Rejected", s["name"])
        show(f"{ROOT}/{folder}")
        d.key("ctrl+v")
        d.until(lambda folder=folder, name=name: exists(f"{ROOT}/{folder}/{name}"), "the file in its folder")

    def menu(top: str, *items: str) -> None:
        d.click(rf'menu "{top}" \(closed')
        for item in items:
            d.click(rf'menu( item)? "{re.escape(item)}"')

    def keys(*names: str) -> None:
        """Writer needs a moment to let go of a picture, and nothing on the screen tells when it has."""
        for name in names:
            d.key(name)
            time.sleep(0.6)

    d.front("LibreOffice Writer")
    menu("Format", "Page Style...")
    d.front("Page Style")
    d.click('page tab "Page"')
    for side in ("Left", "Right", "Top", "Bottom"):
        x, y = d.find(f'spin button "{side}:"')
        d.click((x - 40, y))
        d.key("ctrl+a")
        d.type("2.5 cm\t")
    d.click('button "OK"')
    d.closed("Page Style")
    menu("Insert", "Header and Footer", "Footer")
    d.click('check menu item "Default Page Style"')
    keys("ctrl+e")
    d.type("Page ")
    menu("Insert", "Field", "Page Number")
    d.type(" of ")
    menu("Insert", "Field", "Page Count")
    d.cli.scroll(d.id, 640, 400, "up", 40)
    time.sleep(1)
    d.click((640, 300))
    for i, e in enumerate(p["exhibits"]):
        if i:
            keys("Escape", "ctrl+End", "ctrl+Return")
        d.key("ctrl+1")
        d.type(f"{e['title']}\n{e['code']}, {e['room']}\n")
        d.paste(label_text(p, e))
        d.key("Return", "Return", "ctrl+i")
        d.type(f"{e['maker']}, {e['year']}")
        keys("ctrl+i", "Up")
        menu("Insert", "Image...")
        d.front("Insert Image")
        d.key("ctrl+l")
        d.type(f"{ROOT}/Final/{e['room']}/{file_name(e)}")
        d.settle()
        d.key("Return")
        d.closed("Insert Image")
        time.sleep(1)
        d.key("F4")
        d.front("^Image$")
        x1, y1, x2, y2 = next(x for x in p["shots"] if x["code"] == e["code"])["frame"]
        for label, value in (("width", 12.0), ("height", 12.0 * (y2 - y1 - 4) / (x2 - x1 - 4))):
            x, y = d.find(f'spin button "Enter the {label}')
            d.click((x - 50, y))
            d.key("ctrl+a")
            d.type(f"{value:.2f} cm\t")
        d.click('button "OK"')
        d.closed("^Image$")
    keys("Escape", "ctrl+End", "ctrl+Return")
    d.key("ctrl+F12")
    d.front("Insert Table")
    for label, value in (("Columns", 4), ("Rows", WANTED + 1)):
        x, y = d.find(f'spin button "{label}:"')
        d.click((x - 60, y))
        d.key("ctrl+a")
        d.type(f"{value}\t")
    d.click('button "Insert"')
    d.closed("Insert Table")
    rows = sorted(
        ([e["code"], e["title"], e["room"], str(e["year"])] for e in p["exhibits"]),
        key=lambda r: (r[0][0], int(r[0][2:])),
    )
    d.type("\t".join(cell for row in [["Code", "Title", "Room", "Year"], *rows] for cell in row))
    d.key("Escape", "ctrl+s")
    d.front("^Save$|^Save As$")
    d.settle()
    d.key("ctrl+a")
    d.type(ODT + "\n")
    d.front("labels.odt")
    d.click(r'menu "File" \(closed')
    d.click('menu "Export As"')
    d.click('menu item "Export as PDF..."')
    d.front("PDF Options")
    d.click('button "Export"')
    d.front("^Export$|^Save$")
    d.settle()
    d.key("ctrl+a")
    d.type(PDF + "\n")
    d.until(lambda: d.box.sh(f"pdfinfo {PDF}", check=False).returncode == 0, "the PDF")


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    exhibits, shots = p["exhibits"], {s["code"]: s for s in p["shots"]}
    picture = lambda e: f"{ROOT}/Final/{e['room']}/{file_name(e)}"

    def cropped(
        e: dict[str, Any], by: tuple[int, int, int, int], size: tuple[int, int] | None = None, angle: float = 0
    ) -> Any:
        def damage(end: Path) -> None:
            n = p["shots"].index(shots[e["code"]])
            x1, y1, x2, y2 = framed(shots[e["code"]])
            im = scene(json.dumps(p), n).rotate(angle, Image.Resampling.BICUBIC, center=((x1 + x2) / 2, (y1 + y2) / 2))
            im = im.crop((x1 + by[0], y1 + by[1], x2 - by[2], y2 - by[3]))
            im.resize(size or (WIDE, round(WIDE * im.height / im.width))).save(
                home(end, picture(e)), "JPEG", quality=90
            )

        return damage

    def other_room(end: Path) -> None:
        moved = exhibits[p["moved"]]
        old = home(end, f"{ROOT}/Final/{p['printed'][p['moved']]['room']}/{file_name(moved)}")
        old.parent.mkdir(exist_ok=True)
        home(end, picture(moved)).rename(old)

    def old_title(end: Path) -> None:
        e = exhibits[p["renamed"]]
        home(end, picture(e)).rename(home(end, picture({**e, "title": p["printed"][p["renamed"]]["title"]})))

    def as_png(end: Path) -> None:
        path = home(end, picture(exhibits[0]))
        Image.open(path).copy().save(path, "PNG")

    def changed_original(end: Path) -> None:
        path = home(end, f"{ROOT}/Archive/{exhibits[1]['code']}.png")
        Image.open(path).transpose(Image.Transpose.ROTATE_270).save(path)

    def text(old: str, new: str, many: int = 1) -> Any:
        def damage(end: Path) -> None:
            path, out, found = home(end, ODT), io.BytesIO(), False
            with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as before, zipfile.ZipFile(out, "w") as after:
                for item in before.infolist():
                    data = before.read(item)
                    if item.filename in ("content.xml", "styles.xml") and old.encode() in data:
                        data, found = data.replace(old.encode(), new.encode(), many), True
                    after.writestr(item, data)
            assert found, old
            path.write_bytes(out.getvalue())

        return damage

    def swapped_photos(end: Path) -> None:
        one, other = (home(end, f"{ROOT}/Archive/{exhibits[i]['code']}.png") for i in (0, 1))
        a, b = one.read_bytes(), other.read_bytes()
        one.write_bytes(b)
        other.write_bytes(a)

    def swapped_pictures(end: Path) -> None:
        names = re.findall(
            r'xlink:href="(Pictures/[^"]+)"', zipfile.ZipFile(home(end, ODT)).read("content.xml").decode()
        )
        text(names[0], names[1])(end)

    return {
        "a crop that is 9 pixels too tight on one side": cropped(exhibits[0], (9, 1, 1, 1)),
        "a picture that is half a degree off": cropped(exhibits[4], (3, 3, 3, 3), None, 0.5),
        "a crop that shows the red line": cropped(exhibits[1], (-3, -3, -3, -3)),
        "a picture that was squeezed": cropped(exhibits[2], (0, 0, 0, 0), (WIDE, 460)),
        "a picture in the room from before the correction": other_room,
        "a file with the title from before the correction": old_title,
        "a PNG with the name of a JPEG": as_png,
        "an original that was turned and saved": changed_original,
        "the photos of two clocks were taken for each other": swapped_photos,
        "two pictures changed places in the document": swapped_pictures,
        "a picture is 11 cm wide": text('svg:width="4.72', 'svg:width="4.33'),
        "the page count was typed": text("text:page-count", "text:span", -1),
        "a word is missing in a text": text(label_text(p, exhibits[3]).split()[4] + " ", ""),
        "a photo was forgotten in Inbox": lambda end: home(
            end, f"{ROOT}/Rejected/{next(s['name'] for s in p['shots'] if not s['wanted'])}"
        ).rename(home(end, f"{ROOT}/Inbox/{next(s['name'] for s in p['shots'] if not s['wanted'])}")),
    }
