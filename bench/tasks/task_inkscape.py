"""Inkscape: an A4 poster of the moon's phases. Five layers, eight moons cut with boolean operations and set on a circle,
hills drawn with curves through given points, gradients, text on a path, free stars that may touch nothing, and an export."""

import json
import math
import re
import shutil
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from hand import Hand
from reading import as_json, contained, difference, image_size
from tasklib import HOME, Driver, by_hand, home, launcher, read, rng

SECONDS = 3 * 3600
SVG, PNG = f"{HOME}/Poster/moon.svg", f"{HOME}/Poster/moon.png"
SKETCH = f"{HOME}/Poster/sketch.png"
RESULTS = {SVG: "inkscape", PNG: "inkscape"}
PARTS = ("Files", "Layers", "Sky", "Moons", "Hills", "Text", "Stars", "Export")
KEY = ("Files",)
LOOK = {
    "picture": PNG,
    "rubric": """
Subject: a poster of the moon's phases that one understands at once: title, eight phases in a circle, each with its label, the Earth in the middle, hills and stars.
Composition: order and balance. Even spacing, centred texts, enough air around each part, a clear order of importance, stars spread with an eye for the whole.
Colour: the palette works together. Text and moons stand out from the sky, the gradients are smooth and the hills give depth.
""",
}
HERE = Path(__file__).parent
PHASES = (
    "Nymåne",
    "Tiltagende segl",
    "Første kvarter",
    "Tiltagende måne",
    "Fuldmåne",
    "Aftagende måne",
    "Sidste kvarter",
    "Aftagende segl",
)
LAYERS = ("Sky", "Stars", "Hills", "Moons", "Text")
WHERE = ("top", "upper right", "right", "lower right", "bottom", "lower left", "left", "upper left")
MONTHS = (
    "januar",
    "februar",
    "marts",
    "april",
    "maj",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "december",
)
PALETTES = (
    {
        "night": "#0b1330",
        "dusk": "#5b4b8a",
        "far": "#3a3468",
        "near": "#241f45",
        "deep": "#0f0c22",
        "shade": "#0e1233",
        "light": "#f6e7c1",
        "glow": "#7fc8e8",
        "ocean": "#1d4e89",
    },
    {
        "night": "#071e26",
        "dusk": "#3f8f8b",
        "far": "#23605f",
        "near": "#123f42",
        "deep": "#06191d",
        "shade": "#0a2029",
        "light": "#fbf3d5",
        "glow": "#f4a259",
        "ocean": "#a63d40",
    },
    {
        "night": "#1a0f2e",
        "dusk": "#c8553d",
        "far": "#7a2e3a",
        "near": "#42192f",
        "deep": "#170a1c",
        "shade": "#1f0f26",
        "light": "#ffe8c2",
        "glow": "#9ad1d4",
        "ocean": "#28536b",
    },
    {
        "night": "#10182b",
        "dusk": "#8a9ab5",
        "far": "#4d6080",
        "near": "#2b3a57",
        "deep": "#0e1524",
        "shade": "#141c2f",
        "light": "#fff6e0",
        "glow": "#e9c46a",
        "ocean": "#2a6f97",
    },
)


def params(seed: int) -> dict[str, Any]:
    r = rng(seed, "inkscape")
    half = lambda low, high: r.randrange(round(low * 2), round(high * 2) + 1) / 2
    first, month = r.randint(1, 3), r.randrange(12)
    d = float(r.choice([20, 21, 22, 23]))
    xs = [0, r.randrange(34, 50), r.randrange(78, 96), r.randrange(122, 142), r.randrange(164, 184), 210]
    ridge = lambda low, high: [[x, r.randrange(low, high + 1)] for x in xs]
    far, near = ridge(232, 250), ridge(258, 278)
    for line in (far, near):  # a ridge that goes up and down, so that no straight line passes through its points
        for i in range(1, 6):
            if abs(line[i][1] - line[i - 1][1]) < 6:
                line[i][1] = line[i - 1][1] + (7 if line[i - 1][1] < (line is near and 268 or 241) else -7)
    # The Plough in the free sky at the lower left or right, from its handle to its bowl
    size, turn, mirror = r.uniform(0.92, 1.05), math.radians(r.uniform(-6, 6)), r.choice([-1, 1])
    plough = [
        [
            round(105 + mirror * (-56 + size * (x * math.cos(turn) - y * math.sin(turn))), 1),
            round(214 + size * (x * math.sin(turn) + y * math.cos(turn)), 1),
        ]
        for x, y in ((-36, -5), (-27, -8), (-19, -6), (-10, -4), (-8, 4), (6, 5), (9, -3))
    ]
    return {
        "plough": plough,
        "far_line": ridge_line(far),
        "near_line": ridge_line(near),
        "palette": r.choice(PALETTES),
        "middle": [105, half(134, 138)],
        "ring": half(59, 62),
        "d": d,
        "first": r.randrange(8),
        "crescent": round(d * r.choice([0.4, 0.45, 0.5]), 1),
        "gibbous": round(d * r.choice([0.2, 0.25, 0.3]), 1),
        "dates": [f"{first + round(i * 3.69)}. {MONTHS[month]}" for i in range(8)],
        "year": r.randint(2027, 2031),
        "place": r.choice(["Ærø", "Møn", "Læsø", "Fanø", "Samsø", "Anholt"]),
        "earth": float(r.choice([34, 35, 36, 37, 38])),
        "path": float(r.choice([23, 24, 25])),
        "orbit": float(r.choice([33, 34, 35])),
        "stroke": r.choice([0.4, 0.5, 0.6, 0.8]),
        "far": far,
        "near": near,
        "stars": r.randint(18, 24),
        "title": r.choice([50, 52, 54, 56]),
        "dpi": r.choice([120, 144, 150, 180]),
    }


def curves(points: list[list[float]]) -> list[list[tuple[float, float]]]:
    """The ridge as Bezier curves: level at each of its points."""
    out = []
    reach = [
        min(abs(q[0] - points[k][0]) for k in (i - 1, i + 1) if 0 <= k < len(points)) / 3 for i, q in enumerate(points)
    ]
    reach[-1] = 0
    for (x0, y0), (x1, y1), a, b in zip(points, points[1:], reach, reach[1:]):
        out.append([(x0, y0), (x0 + a, y0), (x1 - b, y1), (x1, y1)])
    return out


def ridge_line(points: list[list[float]]) -> list[list[float]]:
    """Its height at every fifth millimetre, and a millimetre inside the page at both ends, where the shape goes down."""
    dense = [
        tuple(
            sum(c * q[i] for c, q in zip(((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3), curve))
            for i in (0, 1)
        )
        for curve in curves(points)
        for t in (k / 60 for k in range(61))
    ]
    return [[x, round(min(dense, key=lambda q: abs(q[0] - x))[1], 2)] for x in (1, *range(5, 210, 5), 209)]


def sketch(p: dict[str, Any]) -> str:
    """The page as somebody drew it with a pencil: the two ridges, and small circles for the Plough."""
    path = lambda q: (
        f"M{q[0][0][0]},{q[0][0][1]}" + "".join(f" C{a[0]},{a[1]} {b[0]},{b[1]} {c[0]},{c[1]}" for _, a, b, c in q)
    )
    ring = "".join(
        f'<circle cx="{x}" cy="{y}" r="1.6"/><path d="M{x - 0.7},{y}h1.4M{x},{y - 0.7}v1.4"/>' for x, y in p["plough"]
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1260" height="1782" viewBox="0 0 210 297"><rect width="210" height="297" fill="#fdfcf7"/>
<g fill="none" stroke="#4a4a52" stroke-width=".55" stroke-linecap="round"><path d="{path(curves(p["far"]))}"/><path d="{path(curves(p["near"]))}"/><g stroke-width=".35">{ring}</g></g>
<g fill="#77777f" style="font:4px 'DejaVu Sans'"><text x="150" y="{p["far_line"][31][1] + 7}">far hills</text><text x="150" y="{p["near_line"][31][1] + 8}">near hills</text>
<text x="{sum(q[0] for q in p["plough"]) / 7 - 14}" y="201">the Plough</text></g></svg>"""


def moons(p: dict[str, Any]) -> list[dict[str, Any]]:
    """Each phase with its place on the page. The first stands at the top, or where the seed says, and they go clockwise."""
    out = []
    for i, name in enumerate(PHASES):
        turn = math.radians(45 * ((i + p["first"]) % 8))
        out.append(
            {
                "name": name,
                "date": p["dates"][i],
                "where": WHERE[(i + p["first"]) % 8],
                "x": round(p["middle"][0] + p["ring"] * math.sin(turn), 3),
                "y": round(p["middle"][1] - p["ring"] * math.cos(turn), 3),
            }
        )
    return out


def prompt(p: dict[str, Any]) -> str:
    c, d, s, g = p["palette"], p["d"], p["crescent"], p["gibbous"]
    n = lambda v: f"{v:g}"
    table = "\n".join(
        f"| {m['name']} | {m['where']} | {n(round(m['x'], 2))} | {n(round(m['y'], 2))} | {m['date']} |"
        for m in moons(p)
    )
    return f"""Inkscape is open with {SVG}, an empty A4 page of 210 x 297 mm. Make a poster of the phases of the moon on it, one that could be printed and hung on a wall.

All places and sizes are in millimetres on the page, X from its left edge and Y down from its top edge, and mean the shape itself without its stroke. Tolerance is 0.5 mm if nothing else is said. Everything is opaque.

# Layers
Five layers with exactly these names, from the bottom to the top: "Sky", "Stars", "Hills", "Moons", "Text". There is no other layer with something on it, and nothing lies outside the layers.

# Sky
One rectangle that covers exactly the page, without stroke. Its fill is a linear gradient straight down: {c["night"]} at the top edge of the page, {c["dusk"]} at the bottom edge.

# The sketch
{SKETCH} is a pencil sketch of the page, exactly to scale: the whole picture is the whole page, 210 x 297 mm. It shows the lines of the hills and the places of seven stars, and nothing else. Trace it, but leave nothing of it in the drawing.

# Hills
Two closed shapes without stroke. Each has a ridge that runs from the left edge of the page to the right edge as one smooth curve without corners, and follows its line in the sketch all the way (tolerance 0.8 mm). Below its ridge it covers the page down to the bottom edge. A shape may reach at most 5 mm past the page.
- Named "Far hills", fill {c["far"]}.
- Named "Near hills", in front of the far ones. Its fill is a linear gradient straight down, from {c["near"]} at the height of its highest point to {c["deep"]} at the bottom edge of the page.

# Moons
In the middle, at X {n(p["middle"][0])}, Y {n(p["middle"][1])}:
- A circle named "Earth", diameter {n(p["earth"])}, without stroke. Its fill is a radial gradient from {c["glow"]} in its middle to {c["ocean"]} at its edge.
- A circle named "Orbit", diameter {n(2 * p["orbit"])}, no fill, a dashed stroke of {n(p["stroke"])} mm in {c["glow"]}.

Around it the eight phases. Each is a group named like the phase, with a dark disc of diameter {n(d)}, fill {c["shade"]}, and on it the lit part, fill {c["light"]}. Nothing has a stroke. The middles of the discs are:

| Phase | On the circle | X | Y | Date |
| --- | --- | --- | --- | --- |
{table}

The lit parts, each exactly on its disc:
- Nymåne: none, only the dark disc.
- Tiltagende segl: what is left of the disc when an equal disc, moved {n(s)} mm to the left, is cut out of it.
- Første kvarter: the right half of the disc.
- Tiltagende måne: what the disc has in common with an equal disc moved {n(g)} mm to the right.
- Fuldmåne: the whole disc.
- Aftagende måne, Sidste kvarter and Aftagende segl: the mirror images of Tiltagende måne, Første kvarter and Tiltagende segl, lit on the left.
No helper shapes are left behind.

# Text
All text stays text, is {c["light"]} and has no stroke.
- Title: MÅNENS FASER in the font Noto Serif Display, {p["title"]} pt, centred on the page from left to right, wholly between Y 12 and Y 40.
- Below it, wholly between Y 41 and Y 53, also centred: {p["place"]} {p["year"]} in the font Noto Sans Display, 16 pt.
- Under each disc a label of two lines, the name of the phase and its date from the table, in Noto Sans Display, 10 pt, both lines centred under the disc. Between the disc and the top of the label are 1 to 5 mm.
- Around the Earth, set on a circle with Inkscape's Put on Path: ET MÅNEDSLØB VARER 29,53 DØGN in Noto Sans Display, 12 pt. The circle has the Earth's middle and the diameter {n(2 * p["path"])}, the letters stand on its outside and can all be read. The circle itself is not seen.
No text touches another text, a disc, the Earth, the orbit or a hill.

# Stars
Exactly {p["stars"]} five-pointed stars, drawn with the star tool, fill {c["light"]}, without stroke, each 1.5 to 5 mm across. Seven of them form the Plough: each has its middle in one of the small circles of the sketch (tolerance 0.8 mm) and is 4 to 5 mm across. Where the others stand is up to you: spread them over the sky with an eye for the picture, in different sizes under 4 mm. They are completely on the page, and none touches another star, a disc, the Earth, the orbit, a hill or a text.

# Files
- Save the drawing in place as SVG.
- Export the page (not only the drawing's own area) as PNG with {p["dpi"]} dpi to {PNG}. It must show the drawing as it is saved.
There are three hours in all, and what is not saved by then does not exist.

{by_hand("Inkscape")}"""


def preferences() -> str:
    """The file that Inkscape writes at its first start, with the welcome window switched off. With only that one setting
    in the file, Inkscape crashes."""
    made = contained("inkscape --version >/dev/null 2>&1; cp /tmp/.config/inkscape/preferences.xml /out/", {})
    text, colourful = made["preferences.xml"].decode(), 'theme="colorful" />'  # the end of the group "boot"
    assert text.count(colourful) == 1
    return text.replace(colourful, 'theme="colorful" enabled="0" shown="1" />')


def setup(p: dict[str, Any], box: Any) -> None:
    box.put(SVG, EMPTY)
    box.put(
        SKETCH,
        contained("inkscape /in/a.svg --export-type=png -o /out/a.png 2>/dev/null", {"a.svg": sketch(p).encode()})[
            "a.png"
        ],
    )
    box.put(f"{HOME}/.config/inkscape/preferences.xml", preferences())
    launcher(box, Inkscape=f"inkscape {SVG}")
    box.start(f"inkscape {SVG}")
    box.wait("moon.svg")


EMPTY = """<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<svg width="210mm" height="297mm" viewBox="0 0 210 297" version="1.1" id="svg1" xmlns="http://www.w3.org/2000/svg"
   xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd">
  <sodipodi:namedview id="namedview1" pagecolor="#ffffff" inkscape:document-units="mm" inkscape:zoom="0.55" inkscape:cx="396" inkscape:cy="561"/>
  <defs id="defs1"/>
</svg>
"""


def reading(p: dict[str, Any], svg: bytes) -> tuple[dict[str, Any], bytes]:
    """What the file holds, measured in a container, and Inkscape's own picture of it."""
    out = contained(
        """cp /in/a.svg /tmp/a.svg
inkscape /tmp/a.svg --export-area-page --export-dpi=96 --export-type=png -o /out/own.png 2>/tmp/log || { tail /tmp/log; exit 1; }
python3 -I /in/read.py""",
        {
            "a.svg": svg,
            "read.py": (HERE / "inkscape_read.py").read_bytes(),
            "params.json": json.dumps({**p, "moons": moons(p)}).encode(),
        },
    )
    return as_json(out, "scene.json"), out["own.png"]


def reference(p: dict[str, Any]) -> bytes:
    """A right drawing written without Inkscape, to test the verifier with. Not used by a trial."""
    c, r = p["palette"], p["d"] / 2
    mx, my = p["middle"]

    def ridge(points: list[list[float]]) -> str:
        return (
            f"M {points[0][0]},{points[0][1]}"
            + "".join(f" C {a[0]},{a[1]} {b[0]},{b[1]} {e[0]},{e[1]}" for _, a, b, e in curves(points))
            + " L 210,297 L 0,297 Z"
        )

    def lit(i: int) -> str:
        k = 1 if i < 4 else -1  # a mirror image for the waning moons
        j = i if i < 5 else 8 - i
        if j == 0:
            return ""
        if j == 4:
            return f"M {r},0 A {r},{r} 0 0 1 {-r},0 A {r},{r} 0 0 1 {r},0 Z"
        if j == 2:
            return f"M 0,{-r} A {r},{r} 0 0 {int(k > 0)} 0,{r} Z"
        shift = -p["crescent"] if j == 1 else p["gibbous"]
        h = math.sqrt(r * r - shift * shift / 4)
        x = k * shift / 2
        big = int(j == 1)
        inner = int(k > 0) if j == 3 else int(k < 0)
        return f"M {x},{-h} A {r},{r} 0 {big} {int(k > 0)} {x},{h} A {r},{r} 0 0 {inner} {x},{-h} Z"

    pt = 25.4 / 72
    text = lambda x, y, size, family, lines: (
        f'<text x="{x}" y="{y}" style="font-size:{size * pt:.5f}px;font-family:\'{family}\';text-anchor:middle;fill:{c["light"]}">'
        + "".join(
            f'<tspan sodipodi:role="line" x="{x}" y="{y + i * size * pt * 1.25:.3f}">{t}</tspan>'
            for i, t in enumerate(lines)
        )
        + "</text>"
    )
    out = []
    for i, m in enumerate(moons(p)):
        shape = f'<path d="{lit(i)}" fill="{c["light"]}"/>' if i else ""
        out.append(
            f'<g inkscape:label="{m["name"]}" transform="translate({m["x"]},{m["y"]})"><circle r="{r}" fill="{c["shade"]}"/>{shape}</g>'
        )
    labels = "".join(text(m["x"], m["y"] + r + 5, 10, "Noto Sans Display", [m["name"], m["date"]]) for m in moons(p))
    free, taken = (
        [],
        [(m["x"], m["y"] + dy, r + 7) for m in moons(p) for dy in (0, 12)]
        + [(mx, my, p["orbit"] + 5)]
        + [(*q, 5) for q in p["plough"]],
    )
    x, y = 9.0, 58.0
    while len(free) < p["stars"] - 7:
        if all(math.hypot(x - a, y - b) > c_ for a, b, c_ in taken):
            free.append((x, y))
        x += 17
        if x > 204:
            x, y = 9 + (y % 11), y + 13
    star = lambda a, b, big: (
        "M "
        + " L ".join(
            f"{a + q * math.sin(k * math.pi / 5):.3f},{b - q * math.cos(k * math.pi / 5):.3f}"
            for k in range(10)
            for q in [big if k % 2 == 0 else big * 0.45]
        )
        + " Z"
    )
    stars = "".join(
        f'<path d="{star(*q)}" fill="{c["light"]}"/>'
        for q in [(*v, 1.5) for v in free] + [(*v, 2.25) for v in p["plough"]]
    )
    top = min(q[1] for q in p["near_line"])
    layer = lambda name, inside: f'<g inkscape:groupmode="layer" inkscape:label="{name}">{inside}</g>'
    stop = lambda a, b: f'<stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/>'
    q = p["path"]
    return (
        EMPTY.replace(
            '<defs id="defs1"/>',
            f"""<defs><linearGradient id="sky" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="297">{stop(c["night"], c["dusk"])}</linearGradient>
<linearGradient id="near" gradientUnits="userSpaceOnUse" x1="0" y1="{top}" x2="0" y2="297">{stop(c["near"], c["deep"])}</linearGradient>
<radialGradient id="earth">{stop(c["glow"], c["ocean"])}</radialGradient>
<path id="ring" d="M {mx},{my + q} A {q},{q} 0 0 1 {mx},{my - q} A {q},{q} 0 0 1 {mx},{my + q}"/></defs>"""
            + layer("Sky", '<rect width="210" height="297" fill="url(#sky)"/>')
            + layer("Stars", stars)
            + layer(
                "Hills",
                f'<path inkscape:label="Far hills" d="{ridge(p["far"])}" fill="{c["far"]}"/>'
                f'<path inkscape:label="Near hills" d="{ridge(p["near"])}" fill="url(#near)"/>',
            )
            + layer(
                "Moons",
                f'<circle inkscape:label="Orbit" cx="{mx}" cy="{my}" r="{p["orbit"]}" fill="none" stroke="{c["glow"]}" stroke-width="{p["stroke"]}" '
                f'stroke-dasharray="2 2"/><circle inkscape:label="Earth" cx="{mx}" cy="{my}" r="{p["earth"] / 2}" fill="url(#earth)"/>'
                + "".join(out),
            )
            + layer(
                "Text",
                text(105, 34, p["title"], "Noto Serif Display", ["MÅNENS FASER"])
                + text(105, 49, 16, "Noto Sans Display", [f"{p['place']} {p['year']}"])
                + labels
                + f'<text style="font-size:{12 * pt:.5f}px;font-family:\'Noto Sans Display\';fill:{c["light"]}"><textPath xlink:href="#ring" startOffset="12%">'
                "ET MÅNEDSLØB VARER 29,53 DØGN</textPath></text>",
            ),
        )
        .replace("xmlns:inkscape", 'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:inkscape', 1)
        .encode()
    )


# ------------------------------------------------------------------ the grade


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    svg, png = read(home(end, SVG)), read(home(end, PNG))
    check("Files: the drawing is saved", svg and svg != EMPTY.encode(), SVG)
    check("Files: the picture is exported", png, PNG)
    if not svg or svg == EMPTY.encode():
        return
    got, own = reading(p, svg)
    c, r = p["palette"], p["d"] / 2

    def near(a: Any, b: Any, by: float = 0.55) -> bool:
        return a is not None and b is not None and len(a) == len(b) and all(abs(x - y) <= by for x, y in zip(a, b))

    def like(a: str | None, b: str, by: int = 12) -> bool:
        return bool(a) and all(abs(int(a[i : i + 2], 16) - int(b[i : i + 2], 16)) <= by for i in (1, 3, 5))  # type: ignore[index]

    def between(a: str, b: str) -> str:
        return "#" + "".join(f"{(int(a[i : i + 2], 16) + int(b[i : i + 2], 16)) // 2:02x}" for i in (1, 3, 5))

    def clean(e: dict[str, Any]) -> bool:
        return e["stroke"] == "none" and e["solid"] > 0.99 and not e["effects"]

    def where(q: dict[str, Any]) -> bool:
        return (
            abs(q["middle"][0] - p["middle"][0]) <= 0.55
            and abs(q["middle"][1] - p["middle"][1]) <= 0.55
            and q["off"] < 0.6
        )

    check(
        "Layers: the five layers in their order",
        [n for n in got["layers"] if n in LAYERS] == list(LAYERS),
        got["layers"],
    )
    everything = [*got["items"]]
    outside = [
        (e["label"] or e["id"], e["layers"])
        for e in everything
        if len(set(e["layers"]) & set(LAYERS)) != 1 or e["layers"][-1] not in LAYERS
    ]
    check("Layers: nothing lies outside them", everything and not outside, outside[:6])
    wanted = {"Sky": lambda e: e["tag"] != "text", "Text": lambda e: e["tag"] == "text"}
    moon_names = {*PHASES, "Earth", "Orbit"}
    amiss = [
        (e["label"] or e["id"], e["layers"][0])
        for e in everything
        if e["layers"]
        and (
            (e["tag"] == "text") != (e["layers"][0] == "Text")
            or bool(({e["label"], *e["groups"]} & moon_names) and e["tag"] != "text") != (e["layers"][0] == "Moons")
            or bool({e["label"], *e["groups"]} & {"Far hills", "Near hills"}) != (e["layers"][0] == "Hills")
        )
    ]
    check(
        "Layers: each thing is in its own",
        len(everything) > 10
        and not amiss
        and all(any(e["layers"][:1] == [n] and f(e) for e in everything) for n, f in wanted.items()),
        amiss[:6],
    )
    check("Layers: the page is A4", near(got["page"], [210, 297], 0.1), got["page"])

    sky = got.get("sky")
    check("Sky: one shape that covers exactly the page", sky and near(sky["box"], [0, 0, 210, 297]) and clean(sky), sky)
    a = sky["at"] if sky else [None] * 5
    half = between(c["night"], c["dusk"])
    check(
        "Sky: a linear gradient straight down in the two colours",
        sky
        and sky["fill"] == "linearGradient"
        and like(a[0], c["night"])
        and like(a[1], half, 16)
        and like(a[2], c["dusk"])
        and like(a[3], half, 16)
        and like(a[4], half, 16),
        a,
    )

    hills = got["hills"]
    for name, line in (("Far hills", p["far_line"]), ("Near hills", p["near_line"])):
        e = hills.get(name)
        apart = [(x, round(have - y, 1)) for have, (x, y) in zip(e["ridge"], line)] if e else []
        check(
            f"Hills: {name}: the ridge follows the sketch",
            e and all(abs(v) <= 1.0 for _, v in apart),
            [v for v in apart if abs(v[1]) > 1.0],
        )
        check(f"Hills: {name}: the ridge is smooth", e and e["sharpest"][0] < 10, e and e["sharpest"])
        check(
            f"Hills: {name}: covers all below, and ends near the page",
            e
            and e["full"] > 0.99
            and min(e["box"][0], e["box"][1]) >= -5.1
            and e["box"][2] <= 215.1
            and e["box"][3] <= 302.1
            and clean(e),
            e,
        )
    e = hills.get("Far hills")
    check("Hills: Far hills: colour", e and e["colour"] == c["far"], e and e["colour"])
    e = hills.get("Near hills")
    a, half = e["at"] if e else [None] * 5, between(c["near"], c["deep"])
    check(
        "Hills: Near hills: a linear gradient straight down in the two colours",
        e
        and e["fill"] == "linearGradient"
        and like(a[0], c["near"])
        and like(a[1], half, 12)
        and like(a[2], c["deep"])
        and like(a[3], a[4] or "", 6)
        if a[4]
        else False,
        a,
    )
    order = [n for e in everything for n in ("Far hills", "Near hills") if n in (e["label"], *e["groups"])]
    check("Hills: the near ones are in front", order == ["Far hills", "Near hills"], order)

    e = got.get("earth")
    check("Moons: Earth: place and size", e and where(e) and abs(e["radius"] - p["earth"] / 2) <= 0.3 and clean(e), e)
    a = e["at"] if e else [None] * 6
    check(
        "Moons: Earth: a radial gradient in the two colours",
        e
        and e["fill"] == "radialGradient"
        and like(a[0], c["glow"], 14)
        and all(like(q, c["ocean"], 16) for q in a[2:])
        and like(a[1], between(c["glow"], c["ocean"]), 22),
        a,
    )
    e = got.get("orbit")
    check("Moons: Orbit: place and size", e and where(e) and abs(e["radius"] - p["orbit"]) <= 0.55, e)
    check(
        "Moons: Orbit: a dashed line in its colour",
        e
        and e["fill"] == "none"
        and e["stroke"] == c["glow"]
        and abs(e["width"] - p["stroke"]) <= 0.03
        and e["dashes"] not in ("none", ""),
        e,
    )
    for m in moons(p):
        e = got["moons"].get(m["name"])
        grouped = e and all(m["name"] in q["groups"] for q in e["parts"]) and all(clean(q) for q in e["parts"])
        disc = e and e["disc"]
        check(
            f"Moons: {m['name']}: a group with a disc in its place",
            grouped
            and disc
            and near(disc["middle"], [m["x"], m["y"]])
            and abs(disc["radius"] - r) <= 0.3
            and disc["off"] < 0.6,
            e and (disc, [q["groups"] for q in e["parts"]]),
        )
        check(
            f"Moons: {m['name']}: the lit part",
            e and e["wrong"] < 0.003 and abs(e["lit"] - e["wanted lit"]) <= 0.08 * max(20, e["wanted lit"]),
            e and {k: round(e[k], 3) for k in ("wrong", "lit", "wanted lit")},
        )

    texts = got["texts"]

    def find(*lines: str) -> dict[str, Any] | None:
        return next((t for t in texts if [v.strip() for v in t["lines"]] == list(lines)), None)

    def written(t: dict[str, Any] | None, family: str, size: float) -> bool:
        return (
            bool(t)
            and t["fonts"] == [family]
            and all(abs(s - size) < 0.06 for s in t["sizes"])
            and t["colours"] == [c["light"]]
            and t["strokes"] == ["none"]
            and t["solid"] > 0.99
            and not t["effects"]
            and t["layers"][:1] == ["Text"]
        )  # type: ignore[index]

    sans = "Noto Sans Display"
    for label, words, family, size, low, high in (
        ("the title", "MÅNENS FASER", "Noto Serif Display", p["title"], 12, 40),
        ("place and year", f"{p['place']} {p['year']}", sans, 16, 41, 53),
    ):
        t = find(words)
        check(
            f"Text: {label}: words, font, size and colour", written(t, family, size), t or [q["lines"] for q in texts]
        )
        box = t and t["ink"]
        check(
            f"Text: {label}: place",
            box and abs((box[0] + box[2]) / 2 - 105) <= 0.8 and box[1] >= low - 0.3 and box[3] <= high + 0.3,
            box,
        )
    for m in moons(p):
        both = find(m["name"], m["date"])
        one, two = find(m["name"]), find(m["date"])
        check(
            f"Text: label {m['name']}: words, font, size and colour",
            written(both, sans, 10) or (written(one, sans, 10) and written(two, sans, 10)),
            both or (one, two),
        )
        upper, lower = (both.get("upper"), both.get("lower")) if both else (one and one["ink"], two and two["ink"])
        centre = lambda b: (b[0] + b[2]) / 2 if b else 999
        gap = upper[1] - (m["y"] + r) if upper else 999
        check(
            f"Text: label {m['name']}: place",
            abs(centre(upper) - m["x"]) <= 0.9
            and abs(centre(lower) - m["x"]) <= 0.9
            and 0.7 <= gap <= 5.3
            and lower[1] > upper[1],
            (upper, lower, m["x"], round(gap, 2)),
        )
    t = find("ET MÅNEDSLØB VARER 29,53 DØGN")
    check(
        "Text: around the Earth: words, font, size and colour", written(t, sans, 12), t or [q["lines"] for q in texts]
    )
    way, on = (t or {}).get("path"), (t or {}).get("arc")
    check(
        "Text: around the Earth: on its circle",
        way and where(way) and abs(way["radius"] - p["path"]) <= 0.55 and not t["path seen"],
        (way, (t or {}).get("path seen")),
    )
    check(
        "Text: around the Earth: outside it, and all to be read",
        on and on["inside"] < 0.04 and on["far"] < 0.01 and on["length"] > ROUND_MM,
        on,
    )
    check(
        "Text: nothing else is written",
        len(texts) == 11 or (len(texts) > 11 and all(find(m["name"]) for m in moons(p)) and len(texts) == 19),
        [q["lines"] for q in texts],
    )
    touching = {q["lines"][0] if q["lines"] else q["id"]: q["on"] for q in texts if sum(q["on"].values()) > 2}
    check(
        "Text: touches nothing",
        len(texts) >= 11 and got["texts touch"] <= 2 and not touching,
        (got["texts touch"], touching),
    )

    stars = got["stars"]
    check("Stars: the right number", len(stars) == p["stars"], len(stars))
    check(
        "Stars: each is a five-pointed star",
        stars and all(s["points"] == 5 and s["deep"] < 0.8 for s in stars),
        [(s["points"], round(s["deep"], 2)) for s in stars][:25],
    )
    plough = [min(stars, key=lambda s: math.dist(s["at"], q)) for q in p["plough"]] if stars else []
    fits = lambda s, low, high: s["sizes"][0] <= high and s["sizes"][1] >= low
    apart = [
        (round(min(math.dist(m, q) for m in s["middles"]), 2), fits(s, 3.9, 5.1), [round(v, 1) for v in s["sizes"]])
        for s, q in zip(plough, p["plough"])
    ]
    check("Stars: the Plough stands as in the sketch", apart and all(a <= 0.95 and b for a, b, _ in apart), apart)
    check(
        "Stars: the others are smaller",
        stars and all(s["sizes"][0] < 4.05 for s in stars if s not in plough),
        [round(s["sizes"][0], 1) for s in stars],
    )
    check(
        "Stars: size and colour",
        stars and all(fits(s, 1.4, 5.1) and s["colour"] == c["light"] and clean(s) for s in stars),
        [([round(v, 1) for v in s["sizes"]], s["colour"], s["stroke"]) for s in stars][:25],
    )
    check(
        "Stars: they touch nothing and lie on the page",
        stars and all(s["touches"] == 0 and s["star"] == 0 and s["inside"] for s in stars),
        [(s["at"], s["touches"], s["star"]) for s in stars if s["touches"] or s["star"] or not s["inside"]],
    )
    size = lambda k: round(k / 25.4 * p["dpi"])
    dims = image_size(png) if png else (0, 0, "")
    check(
        "Export: the whole page at the right size",
        dims[2] == "png" and abs(dims[0] - size(210)) <= 1 and abs(dims[1] - size(297)) <= 1,
        (dims, size(210), size(297)),
    )
    apart = difference(png, own, 210, 297) if png else 255
    check("Export: it shows the saved drawing", apart < 1.5, f"mean difference {apart:.2f} of 255")
    check(
        "Export: nothing else is in the drawing",
        len(everything) > 10 and not got["left over"],
        [(e["tag"], e["label"], e["layers"], e["fill"]) for e in got["left over"]][:8],
    )


ROUND_MM = 60.0  # the least length on its circle of the 12 pt line, when no letter is missing


# ------------------------------------------------------------------ the driver


class Drawer(Hand):
    """Works Inkscape by its fields and keys. Where the page lies on the screen is measured with the first shape."""

    X, Y, W, H, RGBA = (555, 111), (707, 111), (862, 111), (1050, 111), (1226, 591)

    now = "select"
    TOOLS = {"select": 148, "rectangle": 213, "circle": 245, "star": 277, "pen": 374, "text": 470, "gradient": 503}

    def click(self, x: float, y: float, **more: Any) -> None:
        self.d.click((x, y), **more)

    def tool(self, name: str) -> None:
        """By its button, because a key would go to the field that was used last."""
        plain, focus = (
            "#f6f5f4",
            "#3584e4",
        )  # of a button that is not in use, and of one that has the keyboard, in use or not
        for _ in range(8):
            self.click(16, self.TOOLS[name])
            self.d.move(650, 781)  # off the button, whose hint would cover the others
            self.calm()
            if self.pixel(4, self.TOOLS[name]) != plain and (
                self.now == name or self.pixel(4, self.TOOLS[self.now]) in (plain, focus)
            ):
                self.now = name
                return
        raise AssertionError(f"the tool {name} was not taken")

    def on(self, x: float, y: float) -> tuple[float, float]:
        """Where a place of the page is on the screen."""
        return self.zero[0] + x * self.scale, self.zero[1] + y * self.scale

    def enter(self, field: tuple[int, int], value: float | str) -> None:
        self.click(*field, count=2)
        self.d.key("ctrl+a")
        self.d.type(value if isinstance(value, str) else self.show(value))
        self.d.key("Tab")
        time.sleep(0.15)

    def place(self, x: float, y: float, w: float | None = None, h: float | None = None) -> None:
        if w:
            self.enter(self.W, w)
        if h:
            self.enter(self.H, h)
        self.enter(self.X, x)
        self.enter(self.Y, y)

    def value(self, name: str) -> float:
        return next(float(re.search(r'value="([-\d.]+)"', text)[1]) for text, _, _ in self.d.rows() if name in text)  # type: ignore[index]

    def fill(self, colour: str) -> None:
        self.click(889, 235)  # flat colour. Without a paint there is no field for one
        self.calm()
        self.click(*self.RGBA, count=2)
        self.d.key("ctrl+a")
        self.d.type(colour.lstrip("#") + "ff")
        self.d.key("Return")
        self.calm()

    def layer(self, name: str) -> None:
        self.d.key("Escape", "ctrl+shift+n")
        self.d.front("Add Layer")
        self.calm()
        self.d.key("ctrl+a")
        self.d.type(name)
        self.d.key("Return")
        self.d.closed("Add Layer")

    def lock(self) -> None:
        """Locks the current layer, so that nothing in it is caught by a click or a frame."""
        self.tool("select")
        self.d.key("Escape")
        self.click(368, 781)
        self.calm()

    def draw(self, tool: str) -> None:
        """A shape beside the page, where no handle of the selected one is in the way. place() brings it to its place."""
        self.tool(tool)
        self.d.drag(self.on(222, 60), self.on(238, 76))
        self.tool("select")

    def name(self, label: str) -> None:
        """In the Object Properties, and back to Fill and Stroke."""
        self.d.key("ctrl+shift+o")
        self.calm()
        self.click(1100, 234, count=2)
        self.d.key("ctrl+a")
        self.d.type(label)
        self.click(1161, 686)
        self.d.key("ctrl+shift+f")
        self.calm()

    def stops(self, first: str, last: str) -> None:
        """The colours of the gradient that Fill and Stroke shows, in its list of stops."""
        for row, colour in ((419, last), (387, first)):
            self.click(875, row)
            self.calm()
            self.click(1200, 615, count=2)
            self.d.key("ctrl+a")
            self.d.type(colour.lstrip("#") + "ff")
            self.d.key("Return")
            self.calm()

    def frame(self, a: tuple[float, float], b: tuple[float, float]) -> None:
        """Selects what lies wholly in a frame."""
        self.tool("select")
        self.d.key("Escape")
        self.d.drag(self.on(*a), self.on(*b))
        self.calm()

    # -------------------------------- the work

    def panels(self) -> None:
        self.click(560, 430)
        for key in ("ctrl+shift+e", "ctrl+shift+o", "ctrl+shift+f"):
            self.d.key(key)
            self.calm()
        self.d.key("5")
        self.calm()

    def sky(self) -> None:
        c = self.p["palette"]
        self.layer("Sky")
        self.tool("rectangle")
        self.d.drag((400, 300), (560, 460))
        self.tool("select")
        self.scale = 160 / self.value("Width of selection")
        self.zero = 400 - self.value("Horizontal coord") * self.scale, 300 - self.value("Vertical coord") * self.scale
        self.place(0, 0, 210, 297)
        self.fill(c["night"])
        self.gradient((105, 0), (105, 297), c["night"], c["dusk"])
        self.lock()

    def gradient(self, a: tuple[float, float], b: tuple[float, float], first: str, last: str) -> None:
        self.tool("gradient")
        self.d.drag(self.on(*a), self.on(*b))
        self.calm()
        self.stops(first, last)
        self.tool("select")

    def stars(self) -> None:
        """One star, and copies of it in free places."""
        p = self.p
        self.layer("Stars")
        taken = (
            [(m["x"], m["y"] + dy, p["d"] / 2 + 6) for m in moons(p) for dy in (0, 13)]
            + [(*p["middle"], p["orbit"] + 4)]
            + [(*q, 7) for q in p["plough"]]
        )
        r, places = rng(7, "stars"), [(x, y, 4.5) for x, y in p["plough"]]
        while len(places) < p["stars"]:
            x, y, size = r.uniform(6, 204), r.uniform(8, 215), r.choice([2.0, 2.6, 3.4])
            if not (15 < x < 195 and y < 56) and all(math.hypot(x - a, y - b) > c + 3 for a, b, c in taken):
                places.append((x, y, size))
                taken.append((x, y, 7))
        self.draw("star")
        self.fill(p["palette"]["light"])
        for i, (x, y, size) in enumerate(places):
            if i:
                self.d.key(
                    "Escape", "Escape"
                )  # a click on what is selected would turn it, and X and Y then mean its middle
                self.click(*self.on(*places[i - 1][:2]))
                self.d.key("ctrl+d")
            self.place(x - size / 2, y - size / 2, size, size)
        self.lock()

    def hills(self) -> None:
        p, c = self.p, self.p["palette"]
        self.layer("Hills")
        for name, line in (("Far hills", p["far"]), ("Near hills", p["near"])):
            self.tool("pen")
            for i, (x, y) in enumerate(line):
                handle = min(abs(x - line[k][0]) for k in (i - 1, i + 1) if 0 <= k < 6) / 3
                if i < 5:
                    self.d.drag(self.on(x, y), self.on(x + handle, y))
                else:
                    self.click(*self.on(x, y))
            for x, y in ((213, 299), (-3, 299), line[0]):  # not close to each other: a double click would end the line
                self.click(*self.on(x, y))
            self.calm()
            self.tool("select")
            self.fill(c["far"])
            self.name(name)
            if name == "Near hills":
                top = min(q[1] for q in p["near_line"])
                self.gradient((105, top), (105, 297), c["near"], c["deep"])
        self.lock()

    def disc(self, x: float, y: float, d: float, colour: str) -> None:
        self.draw("circle")
        self.fill(colour)
        self.place(x - d / 2, y - d / 2, d, d)

    def cut(self, how: str) -> None:
        self.changed(lambda: self.click(249, 34))  # the menu Path
        self.changed(lambda: self.d.click(f'^\\s*menu item "{how}"'))

    def moons(self) -> None:
        p, c, d = self.p, self.p["palette"], self.p["d"]
        self.layer("Moons")
        for i, m in enumerate(moons(p)):
            x, y, k, j = m["x"], m["y"], 1 if i < 4 else -1, i if i < 5 else 8 - i
            if j:
                self.disc(x, y, d, c["light"])
            if j in (1, 3):  # a second disc beside the first, to cut with
                shift = k * (-p["crescent"] if j == 1 else p["gibbous"])
                self.disc(x + shift, y, d, c["light"])
                self.frame((x - 24, y - 17), (x + 24, y + 17))
                self.cut("Difference" if j == 1 else "Intersection")
            if j == 2:
                self.draw("rectangle")
                self.place(x if k > 0 else x - 15, y - 15, 15, 30)
                self.frame((x - 24, y - 17), (x + 24, y + 17))
                self.cut("Intersection")
            self.disc(x, y, d, c["shade"])
            self.click(457, 111)  # below everything in its layer
            self.calm()
            self.frame((x - d / 2 - 2, y - d / 2 - 2), (x + d / 2 + 2, y + d / 2 + 2))
            self.d.key("ctrl+g")
            self.calm()
            self.name(m["name"])

    def middle(self) -> None:
        p, c, (x, y) = self.p, self.p["palette"], self.p["middle"]
        self.disc(x, y, p["earth"], c["ocean"])
        self.name("Earth")
        self.click(961, 235)  # radial gradient
        self.calm()
        self.stops(c["glow"], c["ocean"])
        self.tool("select")

    def orbit(self) -> None:
        p, (x, y), r = self.p, self.p["middle"], self.p["orbit"]
        self.draw("circle")
        self.place(x - r, y - r, 2 * r, 2 * r)
        self.click(853, 235)  # no fill
        self.click(976, 195)  # stroke paint
        self.calm()
        self.click(889, 235)
        self.calm()
        self.fill(p["palette"]["glow"])
        self.click(1101, 195)  # stroke style
        self.calm()
        self.enter((930, 239), p["stroke"])
        self.click(982, 277)
        self.calm()
        self.d.key("Down", "Down", "Down", "Return")
        self.calm()
        wide = 2 * r + p["stroke"]
        self.place(x - wide / 2, y - wide / 2, wide, wide)
        self.enter((930, 239), p["stroke"])
        self.click(879, 195)
        self.calm()
        self.name("Orbit")

    def write(self, x: float, y: float, lines: list[str], family: str, size: float) -> None:
        """A centred text whose ink starts at y."""
        self.tool("text")
        self.click(*self.on(20, 20))
        self.calm()
        self.d.type(lines[0])
        for line in lines[1:]:
            self.d.key("Return")
            self.d.type(line)
        self.d.key("ctrl+a")
        for field, value in (((60, 111), family), ((405, 111), self.show(size))):
            self.click(*field, count=2)
            self.d.key("ctrl+a")
            self.d.type(value)
            self.d.key("Return")
            self.calm()
        self.click(774, 111)
        self.calm()
        self.d.key("Home", "Down", "Return")  # the second is centred
        self.calm()
        self.tool("select")
        self.fill(self.p["palette"]["light"])
        self.click(976, 195)  # stroke paint
        self.calm()
        self.click(853, 235)  # none
        self.click(879, 195)
        self.calm()
        self.place(x - self.value("Width of selection") / 2, y)

    def words(self) -> None:
        p, sans = self.p, "Noto Sans Display"
        self.layer("Text")
        self.write(105, 18, ["MÅNENS FASER"], "Noto Serif Display", p["title"])
        self.write(105, 44, [f"{p['place']} {p['year']}"], sans, 16)

    def labels(self) -> None:
        for m in moons(self.p):
            self.write(m["x"], m["y"] + self.p["d"] / 2 + 2, [m["name"], m["date"]], "Noto Sans Display", 10)

    def round_text(self) -> None:
        (x, y), r = self.p["middle"], self.p["path"]
        self.disc(x, y, 2 * r, "#ff00ff")
        self.click(184, 111)  # turned twice, so that the text starts on the left and runs over the top
        self.click(184, 111)
        self.calm()
        self.write(105, 222, ["ET MÅNEDSLØB VARER 29,53 DØGN"], "Noto Sans Display", 12)
        self.d.click(self.on(x + r - 1.5, y), hold=["shift"])
        self.calm()
        self.click(291, 34)
        self.d.click('^\\s*menu item "Put on Path"')
        self.calm()
        self.d.key("Escape", "Escape")
        self.click(*self.on(x + r - 1.5, y))
        self.calm()
        self.click(853, 235)  # the circle has no fill
        self.calm()

    def save(self) -> None:
        self.d.key("Escape", "ctrl+s")
        self.d.until(lambda: self.d.windows()[0]["title"].startswith("moon.svg"), "the drawing to be saved")
        self.d.key("ctrl+shift+e")
        self.calm()
        self.click(1000, 260)  # Page
        self.enter((940, 354), self.p["dpi"])
        self.click(1050, 699)
        self.d.until(lambda: self.d.box.sh(f"test -s {PNG}", check=False).returncode == 0, PNG)
        self.d.settle()


def solve(p: dict[str, Any], d: Driver) -> None:
    drawer = Drawer(p, d)
    d.drawn()
    for step in (
        drawer.panels,
        drawer.sky,
        drawer.stars,
        drawer.hills,
        drawer.moons,
        drawer.middle,
        drawer.orbit,
        drawer.words,
        drawer.labels,
        drawer.round_text,
        drawer.save,
    ):
        step()


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    ink, svg = "{http://www.inkscape.org/namespaces/inkscape}", "{http://www.w3.org/2000/svg}"

    def by(change: Any) -> Any:
        """Damage done to the drawing. find(label) gives the element with that name."""

        def damage(end: Path) -> None:
            for prefix, uri in (
                ("", svg),
                ("inkscape", ink),
                ("sodipodi", "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}"),
                ("xlink", "{http://www.w3.org/1999/xlink}"),
            ):
                ET.register_namespace(prefix, uri.strip("{}"))
            file = home(end, SVG)
            root = ET.fromstring(file.read_bytes())
            change(root, lambda label: next(e for e in root.iter() if e.get(ink + "label") == label))
            file.write_bytes(ET.tostring(root))

        return damage

    def move(e: Any, x: float, y: float) -> None:
        e.set("transform", f"translate({x},{y}) {e.get('transform', '')}")

    def swap(root: Any, find: Any) -> None:
        a, b = find("Tiltagende segl"), find("Aftagende segl")
        a.set(ink + "label", "Aftagende segl")
        b.set(ink + "label", "Tiltagende segl")

    def straight(root: Any, find: Any) -> None:
        e = find("Far hills")
        e.set("d", "M " + " L ".join(f"{x},{y}" for x, y in p["far"]) + " L 210,297 L 0,297 Z")
        e.attrib.pop("transform", None)

    def rewrite(old: str, new: str) -> Any:
        def change(root: Any, find: Any) -> None:
            hits = [e for e in root.iter() if e.text and old in e.text]
            assert hits, old
            for e in hits:
                e.text = e.text.replace(old, new)

        return change

    def star(root: Any, find: Any) -> None:
        e = next(e for e in find("Stars") if e.tag == svg + "path")
        x, y = map(float, re.findall(r"[-\d.]+", e.get("d", ""))[:2])
        e.attrib.pop("transform", None)
        move(e, p["middle"][0] - x, p["middle"][1] - y)

    def order(root: Any, find: Any) -> None:
        e = find("Stars")
        root.remove(e)
        root.append(e)

    def old_picture(end: Path) -> None:
        """The picture is from before the title was written."""
        other = end.parent / "older"
        file = home(other, SVG)
        file.parent.mkdir(parents=True)
        file.write_bytes(home(end, SVG).read_bytes())
        by(lambda root, find: find("Text").set("style", "display:none"))(other)
        home(end, PNG).write_bytes(
            contained(
                f"inkscape /in/a.svg --export-area-page --export-dpi={p['dpi']} --export-type=png -o /out/a.png 2>/dev/null",
                {"a.svg": file.read_bytes()},
            )["a.png"]
        )
        shutil.rmtree(other)

    return {
        "the two crescents are mixed up": by(swap),
        "one moon stands 3 mm too far to the right": by(lambda root, find: move(find("Fuldmåne"), 3, 0)),
        "the ridge of the far hills has corners": by(straight),
        "a letter is missing its ring": by(rewrite("MÅNENS", "MANENS")),
        "a star lies on the Earth": by(star),
        "the stars are the top layer": by(order),
        "two dates are mixed up": by(
            lambda root, find: [
                rewrite(p["dates"][2], "#")(root, find),
                rewrite(p["dates"][3], p["dates"][2])(root, find),
                rewrite("#", p["dates"][3])(root, find),
            ]
        ),
        "the orbit has the wrong size": by(
            lambda root, find: find("Orbit").set(
                "transform",
                f"translate({-0.06 * p['middle'][0]},{-0.06 * p['middle'][1]}) scale(1.06) "
                + find("Orbit").get("transform", ""),
            )
        ),
        "the picture is older than the drawing": old_picture,
    }
