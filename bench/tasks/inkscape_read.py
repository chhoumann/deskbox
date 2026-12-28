"""Runs in the reading container: measures an Inkscape drawing in millimetres on the page. It takes places from the shapes
themselves, whatever way they were drawn, and the ink of texts from Inkscape's own rendering."""

import json
import math
import re
import subprocess
import xml.etree.ElementTree as ET

import numpy as np

S, INK, SODI, XL = (
    "{%s}" % u
    for u in (
        "http://www.w3.org/2000/svg",
        "http://www.inkscape.org/namespaces/inkscape",
        "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
        "http://www.w3.org/1999/xlink",
    )
)
p = json.load(open("/in/params.json"))
root = ET.parse("/tmp/a.svg").getroot()
for prefix, uri in (("", S), ("inkscape", INK), ("sodipodi", SODI), ("xlink", XL)):
    ET.register_namespace(prefix, uri.strip("{}"))
for number, thing in enumerate(root.iter()):  # each text is rendered alone, by its id
    if not thing.get("id"):
        thing.set("id", f"reader-{number}")
ET.ElementTree(root).write("/tmp/a.svg", encoding="utf-8", xml_declaration=True)
by_id = {n.get("id"): n for n in root.iter() if n.get("id")}
STEP = 0.2  # mm, of the masks
# Two points closer than this are one point. Inkscape writes 8 digits, which is 5 decimals from 100 mm on, so each step of a path
# is up to 0.000005 mm off, and a closed path misses its start by the sum. 0.001 mm is that sum for 200 steps, all to one side.
# Without this the way back to the start counts as a piece of the line, and its direction means nothing.
GAP = 0.001
WIDE, HIGH = 210, 297


def length(text: str | None, full: float = 0) -> float:
    m = re.fullmatch(r"\s*([-+\d.eE]+)\s*([a-z%]*)\s*", text or "0")
    if not m:
        return 0.0
    k = {"mm": 96 / 25.4, "cm": 960 / 25.4, "in": 96, "pt": 96 / 72, "pc": 16, "%": full / 100}.get(m[2], 1)
    return float(m[1]) * k


def product(m, n):
    return np.array(m) @ np.array(n)


def matrix(text: str | None):
    out = np.eye(3)
    for name, inner in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in re.split(r"[\s,]+", inner.strip()) if x]
        step = np.eye(3)
        if name == "translate":
            step[0, 2], step[1, 2] = v[0], v[1] if len(v) > 1 else 0
        elif name == "scale":
            step[0, 0], step[1, 1] = v[0], v[-1]
        elif name == "rotate":
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = v[1:] if len(v) == 3 else (0, 0)
            step = np.array([[c, -s, x - c * x + s * y], [s, c, y - s * x - c * y], [0, 0, 1]])
        elif name == "skewX":
            step[0, 1] = math.tan(math.radians(v[0]))
        elif name == "skewY":
            step[1, 0] = math.tan(math.radians(v[0]))
        elif name == "matrix":
            step = np.array([[v[0], v[2], v[4]], [v[1], v[3], v[5]], [0, 0, 1]])
        out = out @ step
    return out


def bezier(*q):
    q = np.array(q)
    chord = sum(np.hypot(*(b - a)) for a, b in zip(q, q[1:]))
    n = max(4, min(400, int(chord / 0.25) + 2))
    t = np.linspace(0, 1, n + 1)[1:, None]
    k = len(q) - 1
    return sum(math.comb(k, i) * (1 - t) ** (k - i) * t**i * q[i] for i in range(k + 1))


def arc(a, rx, ry, turn, large, sweep, b):
    """The points of an elliptical arc, after the SVG specification's appendix on arcs."""
    a, b = np.array(a), np.array(b)
    if not rx or not ry or np.allclose(a, b):
        return np.array([b])
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    x, y = np.array([[c, s], [-s, c]]) @ ((a - b) / 2)
    rx, ry = abs(rx), abs(ry)
    big = (x / rx) ** 2 + (y / ry) ** 2
    if big > 1:
        rx, ry = rx * math.sqrt(big), ry * math.sqrt(big)
    k = math.sqrt(max(0, (rx * ry) ** 2 - (rx * y) ** 2 - (ry * x) ** 2) / ((rx * y) ** 2 + (ry * x) ** 2)) * (
        -1 if large == sweep else 1
    )
    cx, cy = k * rx * y / ry, -k * ry * x / rx
    first = math.atan2((y - cy) / ry, (x - cx) / rx)
    last = math.atan2((-y - cy) / ry, (-x - cx) / rx)
    if sweep and last < first:
        last += math.tau
    if not sweep and last > first:
        last -= math.tau
    t = np.linspace(first, last, max(8, int(abs(last - first) * max(rx, ry) / 0.2)) + 1)[1:]
    middle = np.array([[c, -s], [s, c]]) @ np.array([cx, cy]) + (a + b) / 2
    return np.stack(
        [middle[0] + rx * np.cos(t) * c - ry * np.sin(t) * s, middle[1] + rx * np.cos(t) * s + ry * np.sin(t) * c], 1
    )


def path(d: str):
    """Subpaths as arrays of points."""
    tokens = re.findall(
        r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", re.sub(r"(?<=[aA])[^a-zA-Z]+", split_flags, d)
    )
    out, here, start, now, last = [], None, np.zeros(2), np.zeros(2), None
    i, command = 0, ""

    def take(n: int):
        nonlocal i
        v = [float(x) for x in tokens[i : i + n]]
        i += n
        return v

    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command in "zZ":
                if here:
                    here.append(start)
                    now = start
                last = None
                continue
        low, base = command.lower(), now if command.islower() else np.zeros(2)
        if low == "m":
            now = start = base + take(2)
            here = [now]
            out.append(here)
            command, last = ("l" if command == "m" else "L"), None
            continue
        if here is None or (len(here) > 1 and here[-1] is start):
            here = [now]
            out.append(here)
        if low == "l":
            now = base + take(2)
            here.append(now)
            last = None
        elif low == "h":
            now = np.array([base[0] + take(1)[0], now[1]])
            here.append(now)
            last = None
        elif low == "v":
            now = np.array([now[0], base[1] + take(1)[0]])
            here.append(now)
            last = None
        elif low in "csqt":
            if low == "c":
                v = take(6)
                q = [base + v[:2], base + v[2:4], base + v[4:]]
            elif low == "s":
                v = take(4)
                q = [2 * now - last if last is not None else now, base + v[:2], base + v[2:]]
            elif low == "q":
                v = take(4)
                q = [base + v[:2], base + v[2:]]
            else:
                q = [2 * now - last if last is not None else now, base + take(2)]
            here.extend(bezier(now, *q))
            last, now = q[-2], q[-1]
        elif low == "a":
            v = take(7)
            to = base + v[5:]
            here.extend(arc(now, *v[:3], v[3] != 0, v[4] != 0, to))
            now, last = to, None
        else:
            raise ValueError(f"path command {command}")
    return [np.array(q) for q in out if len(q) > 1]


def split_flags(m) -> str:
    """The flags of an arc may be written without spaces, as in a5 5 0 01 3 4."""
    out, text = [], m[0]
    number, flag = re.compile(r"[\s,]*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"), re.compile(r"[\s,]*([01])")
    at = 0
    while text[at:].strip(" ,\n\t"):
        for i in range(7):
            hit = (flag if i in (3, 4) else number).match(text, at)
            if not hit:
                return m[0]
            out.append(hit[1])
            at = hit.end()
    return " " + " ".join(out) + " "


def outline(node):
    tag = node.tag.removeprefix(S)
    g = lambda k: length(node.get(k))
    if tag == "path":
        return path(node.get("d", ""))
    if tag == "rect":
        x, y, w, h, rx = g("x"), g("y"), g("width"), g("height"), max(g("rx"), g("ry"))
        if rx:
            return [
                np.array(
                    [
                        [x + rx, y],
                        [x + w - rx, y],
                        [x + w, y + rx],
                        [x + w, y + h - rx],
                        [x + w - rx, y + h],
                        [x + rx, y + h],
                        [x, y + h - rx],
                        [x, y + rx],
                        [x + rx, y],
                    ]
                )
            ]
        return [np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]])]
    if tag in ("circle", "ellipse"):
        rx, ry = (g("r"), g("r")) if tag == "circle" else (g("rx"), g("ry"))
        t = np.linspace(0, math.tau, 361)
        return [np.stack([g("cx") + rx * np.cos(t), g("cy") + ry * np.sin(t)], 1)]
    if tag in ("polygon", "polyline", "line"):
        v = (
            [g("x1"), g("y1"), g("x2"), g("y2")]
            if tag == "line"
            else [float(x) for x in re.findall(r"[-+\d.eE]+", node.get("points", ""))]
        )
        q = np.array(v).reshape(-1, 2)
        return [np.concatenate([q, q[:1]]) if tag == "polygon" else q]
    return []


def put(m, q):
    return q @ m[:2, :2].T + m[:2, 2]


NAMES = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "none": "none"}


def hexed(text: str) -> str:
    text = text.strip().lower()
    if m := re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+).*\)", text):
        return "#" + "".join(f"{int(v):02x}" for v in m.groups())
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        return "#" + "".join(c * 2 for c in text[1:])
    return NAMES.get(text, text)


def own_style(node) -> dict:
    keys = (
        "fill",
        "stroke",
        "stroke-width",
        "stroke-dasharray",
        "opacity",
        "fill-opacity",
        "stroke-opacity",
        "display",
        "visibility",
        "font-family",
        "font-size",
        "fill-rule",
        "stop-color",
        "stop-opacity",
        "clip-path",
        "mask",
        "filter",
    )
    out = {k: node.attrib[k] for k in keys if k in node.attrib}
    for part in node.get("style", "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def paint(style: dict, box):
    """The fill as something that gives a colour for a place on the page."""
    fill = style.get("fill", "#000000")
    if not (m := re.match(r"url\(['\"]?#([^)'\"]+)", fill)):
        return {"kind": "none" if hexed(fill) == "none" else "solid", "stops": [[0, hexed(fill)]]}
    node, chain = by_id.get(m[1]), []
    while node is not None and len(chain) < 9:
        chain.append(node)
        node = by_id.get((node.get(XL + "href") or node.get("href") or "").lstrip("#"))
    if not chain:
        return {"kind": "none", "stops": []}
    get = lambda k, other: next((n.get(k) for n in chain if n.get(k) is not None), other)
    stops = next(
        (
            [
                [
                    length(s.get("offset"), 1),
                    hexed(own_style(s).get("stop-color", "#000000")),
                    float(own_style(s).get("stop-opacity", 1)),
                ]
                for s in n
                if s.tag == S + "stop"
            ]
            for n in chain
            if any(s.tag == S + "stop" for s in n)
        ),
        [],
    )
    kind = chain[0].tag.removeprefix(S)
    units = get("gradientUnits", "objectBoundingBox")
    local = matrix(get("gradientTransform", ""))
    if units == "objectBoundingBox":
        (x0, y0), (x1, y1) = box
        local = np.array([[x1 - x0, 0, x0], [0, y1 - y0, y0], [0, 0, 1]]) @ local
    full = 1 if units == "objectBoundingBox" else 0
    names = ("x1", "y1", "x2", "y2") if kind == "linearGradient" else ("cx", "cy", "r", "fx", "fy")
    other = dict(zip(("x1", "y1", "x2", "y2", "cx", "cy", "r"), ("0%", "0%", "100%", "0%", "50%", "50%", "50%")))
    v = {k: length(get(k, other.get(k)), full) for k in names if get(k, other.get(k)) is not None}
    return {"kind": kind, "stops": stops, "v": v, "local": local}


def colour_at(fill: dict, m, x: float, y: float):
    """The colour of a fill at a place on the page, or None."""
    stops = fill["stops"]
    if fill["kind"] in ("none", "solid") or not stops:
        return stops[0][1] if stops and fill["kind"] == "solid" else None
    q = np.linalg.inv(m @ fill["local"]) @ np.array([x, y, 1])
    v = fill["v"]
    if fill["kind"] == "linearGradient":
        a, b = np.array([v["x1"], v["y1"]]), np.array([v["x2"], v["y2"]])
        t = float((q[:2] - a) @ (b - a) / max(1e-9, (b - a) @ (b - a)))
    else:
        t = float(np.hypot(q[0] - v["cx"], q[1] - v["cy"]) / max(1e-9, v["r"]))
    if any(len(s) > 2 and s[2] < 0.99 for s in stops):
        return None
    t = min(1, max(0, t))
    left = [s for s in stops if s[0] <= t] or stops[:1]
    right = [s for s in stops if s[0] >= t] or stops[-1:]
    a, b = left[-1], right[0]
    k = 0 if b[0] == a[0] else (t - a[0]) / (b[0] - a[0])
    rgb = [round(int(a[1][i : i + 2], 16) * (1 - k) + int(b[1][i : i + 2], 16) * k) for i in (1, 3, 5)]
    return "#" + "".join(f"{c:02x}" for c in rgb)


def mask(polygons, x0=0.0, y0=0.0, w=WIDE, h=HIGH, step=STEP, odd=False):
    """Which small squares lie inside: the winding number, counted along each row."""
    cols, rows = round(w / step), round(h / step)
    count = np.zeros((rows, cols + 1), int)
    for q in polygons:
        q = np.concatenate([q, q[:1]])
        u = (q - (x0, y0)) / step - 0.5
        for (ax, ay), (bx, by) in zip(u, u[1:]):
            if ay == by:
                continue
            up = 1 if by > ay else -1
            low, high = (ay, by) if up > 0 else (by, ay)
            r = np.arange(max(0, math.ceil(low)), min(rows, math.ceil(high)))
            if len(r):
                x = np.clip(np.ceil(ax + (r - ay) * (bx - ax) / (by - ay)), 0, cols).astype(int)
                np.add.at(count, (r, x), up)
    wind = np.cumsum(count, 1)[:, :cols]
    return wind % 2 != 0 if odd else wind != 0


# ------------------------------------------------------------------ walk through the drawing

box = [
    float(v)
    for v in re.split(
        r"[\s,]+", root.get("viewBox", f"0 0 {length(root.get('width'))} {length(root.get('height'))}").strip()
    )
]
page = [length(root.get("width", "210mm"), 0) * 25.4 / 96, length(root.get("height", "297mm"), 0) * 25.4 / 96]
to_page = np.array(
    [[page[0] / box[2], 0, -box[0] * page[0] / box[2]], [0, page[1] / box[3], -box[1] * page[1] / box[3]], [0, 0, 1]]
)
items: list = []


def walk(node, m, style, groups, layers, shown, opacity, depth=0) -> None:
    if not isinstance(node.tag, str) or not node.tag.startswith(S) or depth > 60:
        return
    tag = node.tag.removeprefix(S)
    if (
        tag
        in (
            "defs",
            "metadata",
            "title",
            "desc",
            "style",
            "clipPath",
            "mask",
            "symbol",
            "linearGradient",
            "radialGradient",
            "script",
        )
        and depth
    ):
        return
    own = own_style(node)
    style = {
        **{k: v for k, v in style.items() if k not in ("opacity", "display", "clip-path", "mask", "filter")},
        **own,
    }
    shown = shown and own.get("display") != "none" and style.get("visibility") != "hidden"
    opacity *= float(own.get("opacity", 1) or 0)
    m = m @ matrix(node.get("transform"))
    label = node.get(INK + "label") or ""
    if tag in ("svg", "g", "a", "switch"):
        if node.get(INK + "groupmode") == "layer":
            layers = (*layers, label)
        elif tag == "g":
            groups = (*groups, label or node.get("id", ""))
        for child in node:
            walk(child, m, style, groups, layers, shown, opacity, depth + 1)
        return
    if tag == "use":
        target = by_id.get((node.get(XL + "href") or node.get("href") or "").lstrip("#"))
        if target is not None:
            shift = np.array([[1, 0, length(node.get("x"))], [0, 1, length(node.get("y"))], [0, 0, 1]])
            inner = target.get(INK + "label") or ""
            if target.tag == S + "g":
                walk(
                    target, m @ shift, style, (*groups, *([label] if label else [])), layers, shown, opacity, depth + 1
                )
            else:
                items.append(
                    entry(
                        target,
                        m @ shift @ matrix(target.get("transform")),
                        {**style, **own_style(target)},
                        groups,
                        layers,
                        shown,
                        opacity * float(own_style(target).get("opacity", 1)),
                        label or inner,
                        node.get("id"),
                    )
                )
        return
    items.append(entry(node, m, style, groups, layers, shown, opacity, label, node.get("id")))


def entry(node, m, style, groups, layers, shown, opacity, label, ident):
    lines = [q for q in outline(node)]
    scale = math.sqrt(abs(np.linalg.det(m[:2, :2])))
    flat = [put(m, q) for q in lines]
    inner = (np.concatenate(lines).min(0), np.concatenate(lines).max(0)) if lines else ((0, 0), (1, 1))
    fill, stroke = paint(style, inner), hexed(style.get("stroke", "none"))
    width = length(style.get("stroke-width", "1")) * scale
    solid = opacity * float(style.get("fill-opacity", 1))
    return {
        "id": ident,
        "node": node,
        "tag": node.tag.removeprefix(S),
        "label": label,
        "groups": groups,
        "layers": layers,
        "m": m,
        "lines": flat,
        "fill": fill,
        "stroke": stroke
        if stroke != "none" and width > 0.01 and float(style.get("stroke-opacity", 1)) * opacity > 0.01
        else "none",
        "width": width,
        "dashes": style.get("stroke-dasharray", "none"),
        "solid": solid,
        "stroke solid": opacity * float(style.get("stroke-opacity", 1)),
        "shown": shown and opacity > 0.01,
        "odd": style.get("fill-rule") == "evenodd",
        "style": style,
        "scale": scale,
        "effects": [k for k in ("clip-path", "mask", "filter") if style.get(k, "none") != "none"],
    }


walk(root, to_page, {}, (), (), True, 1.0)


def seen(e) -> bool:
    if e["tag"] in ("text", "image"):
        return e["shown"]
    return bool(
        e["shown"] and e["lines"] and ((e["fill"]["kind"] != "none" and e["solid"] > 0.01) or e["stroke"] != "none")
    )


visible = [e for e in items if seen(e)]
texts = [e for e in visible if e["tag"] == "text"]


def around(e):
    q = np.concatenate(e["lines"])
    return [*q.min(0).tolist(), *q.max(0).tolist()]


def round_one(e) -> dict:
    """Middle, radius and how far from a circle a shape is."""
    x0, y0, x1, y1 = around(e)
    c = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    r = np.hypot(*(np.concatenate(e["lines"]) - c).T)
    return {"middle": c.tolist(), "radius": float(r.mean()), "off": float(r.max() - r.min())}


def basic(e) -> dict:
    return {
        "id": e["id"],
        "tag": e["tag"],
        "label": e["label"],
        "layers": e["layers"],
        "groups": e["groups"],
        "fill": e["fill"]["kind"],
        "colour": e["fill"]["stops"][0][1] if e["fill"]["kind"] == "solid" else None,
        "stroke": e["stroke"],
        "width": round(e["width"], 3),
        "dashes": e["dashes"],
        "solid": round(e["solid"], 3),
        "effects": e["effects"],
        "box": around(e) if e["lines"] else None,
    }


# ------------------------------------------------------------------ the ink of each text

ink: dict = {}
if texts:
    ids = [e["id"] for e in texts]
    subprocess.run(
        [
            "inkscape",
            "/tmp/a.svg",
            "--export-id=" + ";".join(ids),
            "--export-id-only",
            "--export-area-page",
            "--export-type=png",
            "--export-dpi=127",
        ],
        capture_output=True,
    )
    for ident in ids:
        raw = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                f"/tmp/a_{ident}.png",
                "-vf",
                "scale=1050:1485:flags=area,format=rgba",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
        ).stdout
        if len(raw) == 1050 * 1485 * 4:
            ink[ident] = np.frombuffer(raw, np.uint8).reshape(1485, 1050, 4)[:, :, 3] > 100


def ink_box(a):
    ys, xs = np.nonzero(a)
    return (
        [float(xs.min() * STEP), float(ys.min() * STEP), float((xs.max() + 1) * STEP), float((ys.max() + 1) * STEP)]
        if len(xs)
        else None
    )


def words(node) -> list[str]:
    """The lines of a text."""
    parts = [n for n in node.iter(S + "tspan") if n.get(SODI + "role") == "line"]
    if (
        not parts and node.find(f".//{S}textPath") is None
    ):  # typed into a frame: each line is a tspan with a place of its own
        parts = [n for n in node.findall(S + "tspan") if n.get("y")]
    return [t for t in (" ".join("".join(n.itertext()).split()) for n in (parts or [node])) if t]


def font(e) -> dict:
    """Family and size of the letters, from the innermost element that holds them."""
    found: list = []

    def down(node, style) -> None:
        own = own_style(node)
        size = own.get("font-size")
        style = {**style, **own}
        if size:
            style["size"] = (
                length(size, style.get("size", 16))
                if not size.endswith("em")
                else float(size[:-2]) * style.get("size", 16)
            )
        if (node.text or "").strip():
            found.append(
                (
                    style.get("font-family", "").strip("'\" "),
                    round(style.get("size", 16) * e["scale"] * 72 / 25.4, 2),
                    hexed(style.get("fill", "#000000")),
                    hexed(style.get("stroke", "none")),
                )
            )
        for child in node:
            if (child.tail or "").strip():
                found.append(
                    (
                        style.get("font-family", "").strip("'\" "),
                        round(style.get("size", 16) * e["scale"] * 72 / 25.4, 2),
                        hexed(style.get("fill", "#000000")),
                        hexed(style.get("stroke", "none")),
                    )
                )
            down(child, style)

    start = dict(e["style"])
    start["size"] = length(start.get("font-size", "16"), 16)
    down(e["node"], start)
    return {
        "fonts": sorted({f[0] for f in found}),
        "sizes": sorted({f[1] for f in found}),
        "colours": sorted({f[2] for f in found}),
        "strokes": sorted({f[3] for f in found}),
    }


# ------------------------------------------------------------------ measures

out: dict = {
    "page": page,
    "items": [basic(e) for e in visible],
    "hidden": [basic(e) for e in items if not seen(e)][:50],
    "layers": [n.get(INK + "label") or "" for n in root if n.get(INK + "groupmode") == "layer"],
    "all layers": [n.get(INK + "label") or "" for n in root.iter(S + "g") if n.get(INK + "groupmode") == "layer"],
}
used: set = set()


def named(label: str, layer: str | None = None):
    hits = [e for e in visible if e["label"] == label and e["tag"] != "text"]
    if not hits:  # a name on a group around one shape
        hits = [e for e in visible if label in e["groups"] and e["tag"] != "text"]
    return hits[0] if len(hits) == 1 else None


def colours(e, places) -> list:
    return [colour_at(e["fill"], e["m"], *q) for q in places]


sky = [e for e in visible if e["layers"] and e["layers"][0] == "Sky" and e["tag"] != "text"]
if len(sky) == 1:
    e = sky[0]
    used.add(id(e))
    out["sky"] = {**basic(e), "at": colours(e, [(105, 1), (105, 148.5), (105, 296), (8, 148.5), (202, 148.5)])}

hills = np.zeros((round(HIGH / STEP), round(WIDE / STEP)), bool)
out["hills"] = {}
for name, line in (("Far hills", p["far_line"]), ("Near hills", p["near_line"])):
    e = named(name)
    if not e:
        continue
    used.add(id(e))
    area = mask(e["lines"], odd=e["odd"])
    hills |= area
    top = np.where(area.any(0), area.argmax(0) * STEP, 999.0)
    filled = [
        bool(area[max(0, int(t / STEP)) + 2 :, i].mean() > 0.995) if t < 290 else False for i, t in enumerate(top)
    ]
    turns = []
    for q in e["lines"]:
        q = np.array([a for a, b in zip(q, np.concatenate([q[1:], q[:1]])) if np.hypot(*(b - a)) > GAP])
        d = np.roll(q, -1, 0) - q
        heading = np.degrees(np.arctan2(d[:, 1], d[:, 0]))
        change = np.abs((heading - np.roll(heading, 1) + 180) % 360 - 180)
        turns += [(float(c), [float(x) for x in s]) for c, s in zip(change, q) if 1 < s[0] < 209 and s[1] < 294]
    highest = min(y for _, y in line)
    out["hills"][name] = {
        **basic(e),
        "ridge": [float(top[min(1049, max(0, int(x / STEP - (x > 209))))]) for x, _ in line],
        "full": float(np.mean(filled)),
        "sharpest": max(turns, default=(999, None)),
        "at": colours(e, [(105, highest), (105, (highest + 297) / 2), (105, 296.5), (8, 290), (202, 290)]),
    }

discs = np.zeros_like(hills)
yy, xx = (np.indices(hills.shape) + 0.5) * STEP
d = p["d"]
out["moons"] = {}
for moon in p["moons"]:
    parts = [e for e in visible if moon["name"] in e["groups"] and e["tag"] != "text"]
    if not parts:
        parts = [e for e in visible if e["label"] == moon["name"] and e["tag"] != "text"]
    if not parts:
        continue
    used.update(map(id, parts))
    size, step = d + 8, 0.1
    x0, y0 = moon["x"] - size / 2, moon["y"] - size / 2
    gy, gx = (np.indices((round(size / step),) * 2) + 0.5) * step
    gx, gy = gx - size / 2, gy - size / 2
    top = np.zeros(gx.shape, int)  # 1 dark, 2 lit, 3 another colour
    for e in parts:
        area = mask(e["lines"], x0, y0, size, size, step, e["odd"])
        colour = e["fill"]["stops"][0][1] if e["fill"]["kind"] == "solid" else ""
        discs |= mask(e["lines"], odd=e["odd"])
        if e["fill"]["kind"] != "none":
            top[area] = {p["palette"]["shade"]: 1, p["palette"]["light"]: 2}.get(colour, 3)
    r = d / 2
    disc = np.hypot(gx, gy) <= r
    i, s, g = [m["name"] for m in p["moons"]].index(moon["name"]), p["crescent"], p["gibbous"]
    side = gx if i < 4 else -gx  # the waning moons are mirror images
    lit = (
        disc
        & {0: gx > 99, 1: np.hypot(side + s, gy) > r, 2: side > 0, 3: np.hypot(side - g, gy) <= r, 4: disc}[
            i if i < 5 else 8 - i
        ]
    )
    want = np.where(lit, 2, np.where(disc, 1, 0))
    wrong = top != want
    # Beside a border a small slip is allowed: what counts is a wrong square whose whole neighbourhood should be of one kind.
    reach = round(0.6 / step)
    deep = np.ones(gx.shape, bool)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            if dx * dx + dy * dy <= reach * reach:
                deep &= np.roll(want, (dy, dx), (0, 1)) == want
    dark = [e for e in parts if e["fill"]["kind"] == "solid" and e["fill"]["stops"][0][1] == p["palette"]["shade"]]
    out["moons"][moon["name"]] = {
        "parts": [basic(e) for e in parts],
        "wrong": float((wrong & deep).sum() / max(1, disc.sum())),
        "lit": float((top == 2).sum() * step * step),
        "wanted lit": float(lit.sum() * step * step),
        "disc": round_one(dark[0]) if dark else None,
    }

earth, orbit = named("Earth"), named("Orbit")
rings = np.zeros_like(hills)
if earth:
    used.add(id(earth))
    c = round_one(earth)
    (x, y), r = c["middle"], c["radius"]
    out["earth"] = {
        **basic(earth),
        **c,
        "at": colours(
            earth, [(x, y), (x + r / 2, y), (x + r * 0.98, y), (x - r * 0.98, y), (x, y - r * 0.98), (x, y + r * 0.98)]
        ),
    }
    rings |= mask(earth["lines"])
if orbit:
    used.add(id(orbit))
    out["orbit"] = {**basic(orbit), **round_one(orbit)}
    c = out["orbit"]
    rings |= np.abs(np.hypot(xx - c["middle"][0], yy - c["middle"][1]) - c["radius"]) < max(STEP, orbit["width"] / 2)

letters = np.zeros(hills.shape, int)
out["texts"] = []
for e in texts:
    area = ink.get(e["id"], np.zeros_like(hills))
    letters += area
    used.add(id(e))
    one = {
        "id": e["id"],
        "layers": e["layers"],
        "lines": words(e["node"]),
        "ink": ink_box(area),
        **font(e),
        "solid": e["solid"],
        "effects": e["effects"],
        "on": {
            "hills": int((area & hills).sum()),
            "discs": int((area & discs).sum()),
            "rings": int((area & rings).sum()),
        },
    }
    ys, xs = np.nonzero(area)
    if len(ys):
        half = (ys.min() + ys.max()) / 2
        one["upper"], one["lower"] = ink_box(area & (yy / STEP < half - 1)), ink_box(area & (yy / STEP > half + 1))
    along = e["node"].find(f".//{S}textPath")
    if along is not None:
        target = by_id.get((along.get(XL + "href") or along.get("href") or "").lstrip("#"))
        if target is not None and outline(target):
            q = [put(e["m"] @ matrix(target.get("transform")), s) for s in outline(target)]
            one["path"] = round_one({"lines": q})
            drawn = [i for i in visible if i["id"] == target.get("id")]
            one["path seen"] = bool(drawn)
            c = one["path"]
            if len(ys):
                away = np.hypot((xs + 0.5) * STEP - c["middle"][0], (ys + 0.5) * STEP - c["middle"][1])
                turn = np.sort(
                    np.degrees(np.arctan2((ys + 0.5) * STEP - c["middle"][1], (xs + 0.5) * STEP - c["middle"][0]))
                )
                gap = max(np.diff(turn).max(initial=0), turn[0] + 360 - turn[-1])
                one["arc"] = {
                    "inside": float((away < c["radius"] - 0.3).mean()),
                    "far": float((away > c["radius"] + 5).mean()),
                    "length": float(math.radians(360 - gap) * c["radius"]),
                }
    out["texts"].append(one)
out["texts touch"] = int((letters > 1).sum())

out["stars"] = []
taken = letters > 0
taken = taken | hills | discs | rings
others = np.zeros_like(hills)
for e in visible:
    if id(e) in used or not e["layers"] or e["layers"][0] != "Stars":
        continue
    used.add(id(e))
    q = np.concatenate(e["lines"])
    area = mask(e["lines"], odd=e["odd"])
    box_ = q.max(0) - q.min(0)
    middles = [(q.min(0) + q.max(0)) / 2]
    q = q[:-1] if np.hypot(*(q[-1] - q[0])) <= GAP else q
    c = q.mean(0)
    fine = np.concatenate(
        [a + (b - a) * np.linspace(0, 1, 12, endpoint=False)[:, None] for a, b in zip(q, np.roll(q, -1, 0))]
    )
    r = np.hypot(*(fine - c).T)
    r = r[np.insert(np.abs(np.diff(r)) > 1e-9, 0, True)]
    peaks = int(((r > np.roll(r, 1)) & (r > np.roll(r, -1)) & (r > 0.8 * r.max())).sum())
    x0, y0, x1, y1 = around(e)
    out["stars"].append(
        {
            **basic(e),
            "points": peaks,
            "across": float(2 * r.max()),
            # What Inkscape shows as width and height is less than the circle around the points. Both are "across".
            "sizes": [float(min(*box_, 2 * r.max())), float(max(*box_, 2 * r.max()))],
            "middles": [[float(v) for v in m] for m in (*middles, c)],
            "deep": float(r.min() / r.max()),
            "touches": int((area & taken).sum()),
            "star": int((area & others).sum()),
            "inside": bool(x0 >= 0 and y0 >= 0 and x1 <= WIDE and y1 <= HIGH),
            "at": [float(v) for v in c],
        }
    )
    others |= area
out["left over"] = [basic(e) for e in visible if id(e) not in used]
json.dump(out, open("/out/scene.json", "w"), default=float)
