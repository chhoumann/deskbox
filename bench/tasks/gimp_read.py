"""Runs in the reading container: reads an XCF file of GIMP 2.10 without GIMP, measures its layers against what the task
asks for, puts them together as GIMP does, and compares that with the exported pictures."""

import json
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
import zlib

import numpy as np

p = json.load(open("/in/params.json"))
data = open("/in/banner.xcf", "rb").read()
KINDS = {0: "RGB", 1: "RGBA", 2: "GRAY", 3: "GRAYA", 4: "INDEXED", 5: "INDEXEDA"}
MODES = {0: "normal", 28: "normal", 3: "multiply", 30: "multiply", 4: "screen", 31: "screen", 61: "pass through"}


class File:
    def __init__(self) -> None:
        if data[:9] != b"gimp xcf ":
            raise ValueError("not an XCF file")
        self.version = 0 if data[9:13] == b"file" else int(data[10:13])
        self.wide = self.version >= 11
        self.at = 14
        self.width, self.height, self.base = self.ints(3)
        self.precision = self.ints(1)[0] if self.version >= 4 else 150
        self.compression, self.layers, self.ppi = 0, [], 72.0
        for kind, blob in self.props():
            if kind == 17:
                self.compression = blob[0]
            elif kind == 19:
                self.ppi = struct.unpack(">2f", blob[:8])[1]
        places = self.pointers()
        for place in places:
            self.layers.append(self.layer(place))
        top = -1
        for one in self.layers:  # GIMP writes the path of positions only for what lies in a group
            if one["path"] is None:
                one["path"] = [top + 1]
            top = max(top, one["path"][0])

    def ints(self, n: int) -> list[int]:
        out = list(struct.unpack_from(f">{n}I", data, self.at))
        self.at += 4 * n
        return out

    def pointer(self) -> int:
        size = 8 if self.wide else 4
        value = int.from_bytes(data[self.at : self.at + size], "big")
        self.at += size
        return value

    def pointers(self) -> list[int]:
        out = []
        while place := self.pointer():
            out.append(place)
        return out

    def text(self) -> str:
        n = self.ints(1)[0]
        out = data[self.at : self.at + max(0, n - 1)].decode("utf-8", "replace")
        self.at += n
        return out

    def props(self) -> list[tuple[int, bytes]]:
        out = []
        while True:
            kind, size = self.ints(2)
            if kind == 0:
                return out
            out.append((kind, data[self.at : self.at + size]))
            self.at += size

    def layer(self, place: int) -> dict:
        self.at = place
        w, h, kind = self.ints(3)
        one = {
            "name": self.text(),
            "width": w,
            "height": h,
            "kind": KINDS.get(kind, "?"),
            "opacity": 1.0,
            "mode": "?",
            "visible": True,
            "x": 0,
            "y": 0,
            "group": False,
            "path": None,
            "text": "",
            "mask": None,
            "mask on": True,
        }
        for key, blob in self.props():
            u = struct.unpack(f">{len(blob) // 4}I", blob[: len(blob) // 4 * 4])
            if key == 6:
                one["opacity"] = u[0] / 255
            elif key == 33:
                one["opacity"] = struct.unpack(">f", blob[:4])[0]
            elif key == 7:
                one["mode"] = MODES.get(u[0], f"mode {u[0]}")
            elif key == 8:
                one["visible"] = bool(u[0])
            elif key == 11:
                one["mask on"] = bool(u[0])
            elif key == 15:
                one["x"], one["y"] = struct.unpack(">2i", blob[:8])
            elif key == 29:
                one["group"] = True
            elif key == 30:
                one["path"] = list(u)
            elif key == 21:
                at = 0
                while at + 4 < len(blob):
                    n = struct.unpack_from(">I", blob, at)[0]
                    label = blob[at + 4 : at + 3 + n]
                    size = struct.unpack_from(">I", blob, at + 8 + n)[0]
                    if label == b"gimp-text-layer":
                        one["text"] = blob[at + 12 + n : at + 12 + n + size].decode("utf-8", "replace").rstrip("\0")
                    at += 12 + n + size
        pixels, mask = self.pointer(), self.pointer()
        one["pixels"] = self.tiles(pixels)
        if mask:
            self.at = mask
            self.ints(2)
            self.text()
            self.props()
            one["mask"] = self.tiles(self.pointer())[:, :, 0]
        return one

    def tiles(self, place: int):
        self.at = place
        w, h, bpp = self.ints(3)
        level = self.pointer()
        self.at = level
        w, h = self.ints(2)
        channels = bpp if self.precision in (100, 150) else None
        if channels is None or w * h > 60_000_000:
            raise ValueError(f"precision {self.precision}, size {w} x {h}")
        out = np.zeros((h, w, bpp), np.uint8)
        places = self.pointers()
        for i, at in enumerate(places):
            x, y = i % -(-w // 64) * 64, i // -(-w // 64) * 64
            tw, th = min(64, w - x), min(64, h - y)
            size = tw * th * bpp
            if self.compression == 0:
                tile = np.frombuffer(data, np.uint8, size, at).reshape(th, tw, bpp)
            elif self.compression == 2:
                tile = np.frombuffer(
                    zlib.decompressobj().decompress(data[at : at + size * 2 + 1000]), np.uint8, size
                ).reshape(th, tw, bpp)
            else:
                planes = []
                for _ in range(bpp):
                    plane = bytearray()
                    while len(plane) < tw * th:
                        code = data[at]
                        at += 1
                        if code < 127:
                            plane += data[at : at + 1] * (code + 1)
                            at += 1
                        elif code == 127:
                            n = data[at] << 8 | data[at + 1]
                            plane += data[at + 2 : at + 3] * n
                            at += 3
                        elif code == 128:
                            n = data[at] << 8 | data[at + 1]
                            plane += data[at + 2 : at + 2 + n]
                            at += 2 + n
                        else:
                            n = 256 - code
                            plane += data[at : at + n]
                            at += n
                    planes.append(np.frombuffer(bytes(plane), np.uint8, tw * th))
                tile = np.stack(planes, 1).reshape(th, tw, bpp)
            out[y : y + th, x : x + tw] = tile
        return out


def rgba(one):
    q = one["pixels"]
    if q.shape[2] == 1:
        q = np.repeat(q, 3, 2)
    if q.shape[2] == 2:
        q = np.concatenate([np.repeat(q[:, :, :1], 3, 2), q[:, :, 1:]], 2)
    if q.shape[2] == 3:
        q = np.concatenate([q, np.full((*q.shape[:2], 1), 255, np.uint8)], 2)
    return q


def linear(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def gamma(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


W, H = 1600, 900


def on_canvas(one, plane, empty=0):
    """A layer's plane where it lies on the canvas."""
    out = np.full((H, W, *plane.shape[2:]), empty, plane.dtype)
    x0, y0 = max(0, one["x"]), max(0, one["y"])
    x1, y1 = min(W, one["x"] + plane.shape[1]), min(H, one["y"] + plane.shape[0])
    if x1 > x0 and y1 > y0:
        out[y0:y1, x0:x1] = plane[y0 - one["y"] : y1 - one["y"], x0 - one["x"] : x1 - one["x"]]
    return out


def alpha(one, with_mask=True):
    """How much of a layer shows at each place of the canvas, without the layer's own opacity."""
    a = on_canvas(one, rgba(one)[:, :, 3]) / 255
    if with_mask and one["mask"] is not None and one["mask on"]:
        a = a * on_canvas(one, one["mask"]) / 255
    return a


image = File()
layers = image.layers
for one in layers:  # the group a layer lies in, from its path of positions
    one["in"] = None
    if one["path"] and len(one["path"]) > 1:
        parents = [q for q in layers if q["path"] == one["path"][:-1]]
        one["in"] = parents[0]["name"] if parents else "?"
tops = [q for q in layers if not one["path"] or len(q["path"] or [0]) == 1]


def shown(one) -> bool:
    parents = [
        q for q in layers if one["path"] and q["path"] and q is not one and q["path"] == one["path"][: len(q["path"])]
    ]
    return one["visible"] and all(q["visible"] for q in parents)


out: dict = {
    "size": [image.width, image.height],
    "version": image.version,
    "layers": [
        {
            k: q[k]
            for k in ("name", "width", "height", "kind", "opacity", "mode", "visible", "x", "y", "group", "in", "text")
        }
        | {"mask": q["mask"] is not None, "mask on": q["mask on"]}
        for q in layers
    ],
}


def raw(path: str, size: str | None = None, kind: str = "rgb24"):
    n = {"rgb24": 3, "rgba": 4, "gray": 1}[kind]
    probe = (
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                path,
            ],
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .split(",")
    )
    w, h = map(int, size.split("x")) if size else (int(probe[0]), int(probe[1]))
    scale = ["-vf", f"scale={w}:{h}:flags=area"] if size else []
    bytes_ = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, *scale, "-frames:v", "1", "-pix_fmt", kind, "-f", "rawvideo", "-"],
        capture_output=True,
    ).stdout
    return np.frombuffer(bytes_, np.uint8).reshape(h, w, n)


def named(name: str):
    hits = [q for q in layers if q["name"] == name]
    return hits[0] if len(hits) == 1 else None


def box(a, least=0.5):
    ys, xs = np.nonzero(a > least)
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None


def mean_colour(one, least=0.98):
    q = rgba(one)
    solid = q[q[:, :, 3] >= least * 255][:, :3]
    return (
        {"colour": [float(v) for v in np.median(solid, 0)], "spread": float(solid.std(0).max())} if len(solid) else None
    )


def blur(v, sigma):
    r = int(sigma * 3) + 1
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    for axis in (0, 1):
        v = np.apply_along_axis(lambda line: np.convolve(np.pad(line, r, "edge"), k, "valid"), axis, v)
    return v


def rough(v) -> float:
    """How much fine detail a picture has."""
    v = v.astype(float)
    return float(np.abs(np.diff(v, 2, 0)).mean() + np.abs(np.diff(v, 2, 1)).mean())


# ------------------------------------------------------------------ the parts of the task

if one := named("Background"):
    got = on_canvas(one, rgba(one))
    want = raw("/in/landscape.jpg", "1600x1000")
    flip = want[:, ::-1]
    shift = p["landscape"]["shift"]
    grey = lambda q: q[:, :, :3].astype(float).mean(2)
    right, plain = flip[shift : shift + H], want[shift : shift + H]
    soft = np.stack([blur(right[:, :, c].astype(float), p["landscape"]["blur"]) for c in range(3)], 2)
    small = lambda q: q[4::8, 4::8].astype(float)
    rows = {
        d: float(np.abs(small(grey(got)) - small(grey(flip[max(0, shift + d) : shift + d + H]))).mean())
        for d in range(-shift, 101 - shift, 5)
        if flip[max(0, shift + d) : shift + d + H].shape[0] == H
    }
    out["background"] = {
        "opaque": float((got[:, :, 3] > 250).mean()),
        "off": float(np.abs(got[:, :, :3] - soft).mean()),
        "not mirrored": float(np.abs(small(grey(got)) - small(grey(plain))).mean()),
        "mirrored": rows.get(0),
        "best row": min(rows, key=rows.get),
        "detail": rough(grey(got)),
        "wanted detail": rough(grey(np.round(soft))),
        "sharp detail": rough(grey(right)),
    }

if one := named("Shade"):
    a = on_canvas(one, one["mask"]).astype(float) if one["mask"] is not None else np.zeros((H, W))
    line = a.mean(0) if p["left"] else a.mean(0)[::-1]
    end = p["shade"]["end"]
    ideal = np.clip(1 - np.arange(W) / end, 0, 1)
    out["shade"] = {
        **(mean_colour(one) or {}),
        "covers": float((on_canvas(one, rgba(one)[:, :, 3]) > 250).mean()),
        "at": [float(line[i]) for i in (2, end // 2, end - 3, min(W - 1, end + 60))],
        "falls": bool((np.diff(line) <= 1.5).all()),
        "rows differ": float((a.max(0) - a.min(0)).max()),
        "off": float(
            min(
                np.abs(line / 255 - ideal).max(),
                np.abs(gamma(line / 255) - ideal).max(),
                np.abs(linear(line / 255) - ideal).max(),
            )
        ),
    }

REACH = (
    3.5  # pixels: 2 that the text allows, 1 because both outlines are read to a whole pixel, 0.5 for placing the photo
)


def astray(a, b) -> int:
    """How many pixels of the outline of a lie further than REACH from the outline of b."""

    def outline(m):
        return m & ~np.logical_and.reduce([np.roll(m, way, (0, 1)) for way in ((0, 1), (0, -1), (1, 0), (-1, 0))])

    line, near_by = outline(b), np.zeros_like(b)
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            if dy * dy + dx * dx <= REACH**2:
                near_by |= np.roll(line, (dy, dx), (0, 1))
    return int((outline(a) & ~near_by).sum())


product = named("Product")
truth = raw("/in/alpha.png", None, "gray")[:, :, 0] / 255
if product:
    a = alpha(product)
    solid = a > 0.5
    where = box(a)
    q = p["product"]
    scale = q["height"] / q["tall"]  # pixels of the banner for each pixel of the photo
    ys, xs = np.indices((H, W))
    photo = raw("/in/product.jpg").astype(float)

    def placed(what, size: float, x: float, foot: float, at=(ys, xs)):
        """The photo, or its true outline, as it lies on the canvas with the product in that size at that place, and where it has pixels."""
        u, v = (
            ((at[1] + 0.5 - x) / size + q["centre"]).astype(int),
            ((at[0] + 0.5 - foot) / size + q["low"]).astype(int),
        )
        fits = (u >= 0) & (v >= 0) & (u < what.shape[1]) & (v < what.shape[0])
        out_ = np.zeros((*fits.shape, *what.shape[2:]))
        out_[fits] = what[v[fits], u[fits]]
        return out_, fits

    ideal, fits = placed(truth, scale, q["x"], q["foot"])
    ideal_box = box(ideal)
    pixels = rgba(product)
    own, there = on_canvas(product, pixels)[:, :, :3].astype(float), on_canvas(product, pixels[:, :, 3]) > 250

    # Where the photo itself lies, found on its pixels. The box of the cut cannot tell: a product 3 pixels too high and a cut
    # 2 pixels tight are both allowed, and each would be taken for a fault of the other.
    def differs(spot, every: int) -> float:
        """On every so many-th pixel of each row and column."""
        want, fits_ = placed(photo, *spot, (ys[::every, ::every], xs[::every, ::every]))
        both = fits_ & there[::every, ::every]
        return float(np.abs(own[::every, ::every][both] - want[both]).mean()) if both.any() else 255.0

    spot = (
        [scale, q["x"] + (where[0] + where[2] - ideal_box[0] - ideal_box[2]) / 2, q["foot"] + where[3] - ideal_box[3]]
        if where
        else [scale, q["x"], q["foot"]]
    )
    # Size and foot also move together. The photo is placed by its lowest point, so a wrong size looks right for a while
    # when the foot is wrong with it, and each alone would only make it worse.
    ways = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 0, -1)]
    # The last steps look at every pixel: on fewer, a size that is almost a pixel wrong can seem the better one.
    for size, step, every in ((0.008, 3, 3), (0.004, 1.5, 3), (0.002, 0.8, 3), (0.001, 0.4, 3), (0.0005, 0.2, 1)):
        least_off = differs(spot, every)
        for _ in range(40):
            near_by = [
                [spot[0] + sign * a * size, spot[1] + sign * b * step, spot[2] + sign * c * step]
                for a, b, c in ways
                for sign in (-1, 1)
            ]
            off, best = min((differs(n, every), n) for n in near_by)
            if off >= least_off:
                break
            least_off, spot = off, best
    real = placed(truth, *spot)[0]
    want = real > 0.5
    near, core = np.zeros_like(want), ~np.zeros_like(want)
    for dy in range(-2, 3):  # two pixels on either side of the outline are nobody's fault
        for dx in range(-2, 3):
            moved = np.roll(want, (dy, dx), (0, 1))
            near |= moved
            core &= moved
    # The least overlap of a cut that is two pixels too wide, or too narrow, all the way: what the text still allows.
    least = min(want.sum() / max(1, near.sum()), core.sum() / max(1, want.sum()))
    cut = {
        "overlap": float((solid & want).sum() / max(1, (solid | want).sum())),
        "allowed": float(least),
        "wall left": float((solid & ~near).sum() / max(1, want.sum())),
        "eaten": float((~solid & core).sum() / max(1, want.sum())),
        "astray": astray(solid, want),
        "missed": astray(want, solid),
    }
    outside = (on_canvas(product, pixels[:, :, 3]) / 255)[fits & (ideal < 0.02)]
    inner = real > 0.99
    out["product"] = {
        # The photo is placed by the middle and the lowest point of the product.
        "height off": round(q["height"] * (spot[0] / scale - 1), 1) if where else None,
        "place off": [round(spot[1] - q["x"], 1), round(spot[2] - q["foot"], 1)] if where else None,
        "cut": cut if where else None,
        "wall kept under the mask": float((outside > 0.9).mean()) if outside.size else 0.0,
        "colour off": float(np.abs(own[inner] - placed(photo, *spot)[0][inner]).mean()) if inner.any() else 255.0,
    }

if one := named("Shadow"):
    a = alpha(one)
    total = a.sum()
    ys, xs = np.indices((H, W))
    q = rgba(one)
    heavy = q[q[:, :, 3] > 40][:, :3]
    out["shadow"] = {
        "middle": [float((a * xs).sum() / total), float((a * ys).sum() / total)] if total else None,
        "box": box(a, 0.1),
        "half": box(a, 0.5 * a.max()) if total else None,
        "strongest": float(a.max()),
        "soft": float(((a > 0.05) & (a < 0.9 * a.max())).sum() / max(1, (a > 0.05).sum())),
        "dark": float(heavy.max()) if len(heavy) else 255.0,
    }

if one := named("Glow"):
    want = raw("/in/light.png").astype(float)
    out["glow"] = {
        "off": float(np.abs(on_canvas(one, rgba(one))[:, :, :3] - want).mean()),
        "covers": float((alpha(one) > 0.98).mean()),
    }

if one := named("Button"):
    a = alpha(one)
    own, r = box(a) or [0, 0, 1, 1], p["button"]["radius"]
    bx, by, bw, bh = (
        own[0],
        own[1],
        own[2] - own[0],
        own[3] - own[1],
    )  # its place is checked by itself, so the corners go by its own box
    ys, xs = np.indices((H, W)) + 0.5
    cx, cy = np.clip(xs, bx + r, bx + bw - r), np.clip(ys, by + r, by + bh - r)
    want = np.hypot(xs - cx, ys - cy) <= r
    out["button"] = {
        **(mean_colour(one) or {}),
        "box": box(a),
        "overlap": float(((a > 0.5) & want).sum() / ((a > 0.5) | want).sum()),
    }

if one := named("Logo"):
    a = alpha(one)
    where = box(a, 0.4)
    mark = 1 - raw("/in/logo.png", None, "gray")[:, :, 0] / 255
    m = box(mark)
    out["logo"] = {**(mean_colour(one, 0.9) or {}), "box": where}
    if where and where[2] - where[0] > 10 and where[3] - where[1] > 10:
        ys, xs = np.indices((where[3] - where[1], where[2] - where[0])) + 0.5
        u = (xs / (where[2] - where[0]) * (m[2] - m[0]) + m[0]).astype(int)
        v = (ys / (where[3] - where[1]) * (m[3] - m[1]) + m[1]).astype(int)
        want, have = mark[v, u] > 0.5, a[where[1] : where[3], where[0] : where[2]] > 0.5
        out["logo"]["overlap"] = float((want & have).sum() / max(1, (want | have).sum()))


def letters(parts: dict, words: str) -> dict:
    """The words, and the fonts and sizes in pixels that its letters are shown in. What was changed on the canvas stands in the
    markup and goes before the values of the whole text. Sizes there are points times 1024."""
    size = float(re.findall(r"[\d.]+", parts.get("font-size", "0"))[0])
    if "point" in parts.get("font-size-unit", ""):
        size *= image.ppi / 72
    seen = []

    def down(node, font: str, size: float) -> None:
        font = node.get("font") or node.get("font_family") or node.get("face") or font
        if (node.get("size") or "").isdigit():
            size = int(node.get("size")) / 1024 * image.ppi / 72
        seen.append((node.text or "", font, size))
        for child in node:
            down(child, font, size)
            seen.append((child.tail or "", font, size))

    base = parts.get("font", "").strip('" ')
    if "markup" in parts:
        down(ET.fromstring(words), base, size)
    else:
        seen.append((words, base, size))
    shown_ = [s for s in seen if s[0].strip()]
    return {
        "words": "".join(s[0] for s in seen),
        "fonts": sorted({s[1] for s in shown_}),
        "sizes": sorted({round(s[2], 2) for s in shown_}),
    }


out["texts"] = {}
for one in layers:
    if one["text"]:
        parts = dict(
            re.findall(
                r'\((text|markup|font|color[^ ]*|font-size|font-size-unit)\s+((?:"(?:[^"\\]|\\.)*")|[^()]*(?:\([^)]*\))?)\)',
                one["text"],
            )
        )
        words = parts.get("text") or parts.get("markup") or '""'
        words = (
            re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), words.strip()[1:-1])
            .replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\\\", "\\")
        )
        if re.search(r"[\x80-\xff]", words):  # GIMP writes letters beyond ASCII as octal bytes
            try:
                words = words.encode("latin-1").decode("utf-8")
            except UnicodeError:
                pass
        q = rgba(one)
        solid = q[q[:, :, 3] > 250][:, :3]
        out["texts"][one["name"]] = {
            **letters(parts, words),
            "colour": [float(v) for v in np.median(solid, 0)] if len(solid) else None,
            "box": box(alpha(one), 0.3),
            "raw": one["text"][:400],
        }


# ------------------------------------------------------------------ put together as GIMP does, and compared with the exports

canvas = np.zeros((H, W, 4))  # linear light, not multiplied by alpha


def lay(one, below, factor=1.0):
    colour = linear(on_canvas(one, rgba(one))[:, :, :3] / 255)
    a = alpha(one) * one["opacity"] * factor
    base, ab = below[:, :, :3], below[:, :, 3]
    if one["mode"] == "multiply":
        colour = np.where(ab[:, :, None] > 0, colour * base, colour)
        a = np.minimum(a, ab)
    elif one["mode"] == "screen":
        colour = np.where(ab[:, :, None] > 0, linear(1 - (1 - gamma(colour)) * (1 - gamma(base))), colour)
        a = np.minimum(a, ab)
    new = a + ab * (1 - a)
    mixed = (colour * a[:, :, None] + base * (ab * (1 - a))[:, :, None]) / np.maximum(new, 1e-6)[:, :, None]
    return np.concatenate([mixed, new[:, :, None]], 2)


for one in reversed(layers):
    if one["group"] or not shown(one) or one["mode"] == "?":
        continue
    factor = (
        np.prod(
            [q["opacity"] for q in layers if q["group"] and one["path"] and q["path"] == one["path"][: len(q["path"])]]
        )
        if one["path"]
        else 1.0
    )
    canvas = lay(one, canvas, factor)
flat = gamma(canvas[:, :, :3]) * 255
out["opaque"] = float((canvas[:, :, 3] > 0.99).mean())
out["exports"] = {}
for name in ("banner.webp", "banner-small.png"):
    try:
        got = raw(f"/in/{name}")
    except (OSError, ValueError, IndexError):
        continue
    small = raw(f"/in/{name}", "64x36").astype(float)
    mine = flat.reshape(36, 25, 64, 25, 3).mean((1, 3))
    whole = open(f"/in/{name}", "rb").read()
    start, kinds, at = whole[:16], [], 12
    while start[:4] == b"RIFF" and at + 8 <= len(whole):  # the chunks of a WebP file. VP8L is the lossless picture
        kinds.append(whole[at : at + 4].decode("latin-1"))
        at += 8 + int.from_bytes(whole[at + 4 : at + 8], "little") + (whole[at + 4] & 1)
    out["exports"][name] = {
        "size": [got.shape[1], got.shape[0]],
        "off": float(np.abs(small - mine).mean()),
        "worst": float(np.abs(small - mine).mean(2).max()),
        "kind": " ".join(kinds) if kinds else "PNG" if start[1:4] == b"PNG" else start[:4].hex(),
    }
np.save("/tmp/flat.npy", flat)
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "1600x900",
        "-i",
        "-",
        "/out/flat.png",
    ],
    input=flat.astype(np.uint8).tobytes(),
)
json.dump(out, open("/out/banner.json", "w"), default=float)
