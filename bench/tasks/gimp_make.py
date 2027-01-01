"""Runs in the reading container: paints the source pictures of a seed, writes a right end state to test the verifier with,
and damages an end state for the wrong ones. gimp_make.py pictures | reference | damage"""

import json
import struct
import subprocess
import sys
import zlib

import numpy as np

p = json.load(open("/in/params.json"))
what = sys.argv[1]
r = np.random.default_rng(p["seed"])
W, H = 1600, 900


def rgb(text: str):
    return np.array([int(text[i : i + 2], 16) for i in (1, 3, 5)], float)


def save(q, path: str) -> None:
    h, w = q.shape[:2]
    kind = {1: "gray", 3: "rgb24", 4: "rgba"}[q.shape[2]]
    extra = (
        ["-q:v", "2", "-pix_fmt", "yuvj444p"]
        if path.endswith(".jpg")
        else ["-lossless", "0", "-quality", "85"]
        if path.endswith(".webp")
        else []
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", kind, "-s", f"{w}x{h}", "-i", "-", *extra, path],
        input=np.clip(q, 0, 255).astype(np.uint8).tobytes(),
        check=True,
    )


def noise(n: int, waves: int, rough: float):
    """A line of hills: waves of random phase, each finer and lower than the one before."""
    x = np.linspace(0, 1, n)
    return sum(
        r.uniform(0.5, 1) * rough**k * np.sin(2 * np.pi * (2**k * r.uniform(0.7, 1.3) * x + r.random()))
        for k in range(waves)
    )


def landscape():
    w, h = 2400, 1500
    c = [rgb(v) for v in p["landscape"]["colours"]]  # sky above, sky at the horizon, far hills, near hills
    y, x = np.mgrid[0:h, 0:w].astype(float)
    horizon = 0.62 * h
    t = np.clip(y / horizon, 0, 1)[:, :, None] ** 1.3
    q = c[0] * (1 - t) + c[1] * t
    sun = 0.77 * w, 0.5 * h  # on the right. The task mirrors it
    d = np.hypot(x - sun[0], y - sun[1])
    q += (255 - q) * (np.exp(-((d / 330) ** 2)) * 0.55 + np.exp(-((d / 1000) ** 2)) * 0.25)[:, :, None]
    q[d < 62] = [255, 246, 220]
    for i in range(6):
        k = i / 5
        line = horizon - 110 + i * 105 + noise(w, 9, 0.55) * (95 - 6 * i)
        depth = np.clip((y - line) / 420, 0, 1)
        colour = c[2] * (1 - k) + c[3] * k
        layer = colour[None, None] * (1.15 - 0.45 * depth[:, :, None])
        q = np.where((y > line)[:, :, None], layer, q)
    trees = horizon + 250 + noise(w, 6, 0.6) * 25 - np.abs(r.normal(0, 1, w // 6).repeat(6)[:w]) * 26
    ground = (c[3] * 0.8 + c[1] * 0.22)[None, None] * (0.75 + 0.5 * np.clip((y - trees) / 250, 0, 1))[:, :, None]
    q = np.where((y > trees)[:, :, None], ground, q)
    return np.clip(q + r.normal(0, 2.2, (h, w, 1)), 0, 255)


def light():
    q = np.zeros((H, W, 3))
    y, x = np.mgrid[0:H, 0:W].astype(float)
    centre = p["product"]["x"]
    colour = rgb(p["glow"]["colour"])
    for _ in range(38):
        a, b, size = r.normal(centre, 230), r.uniform(40, 860), r.uniform(10, 46)
        d = np.hypot(x - a, y - b)
        q += colour * (np.clip((size - d) / 2.5, 0, 1) * r.uniform(0.06, 0.3))[:, :, None]
    q += colour * (np.exp(-(((x - centre) / 420) ** 2 + ((y - 380) / 330) ** 2)) * 0.42)[:, :, None]
    return np.clip(q, 0, 255)


def logo():
    n = 1200
    y, x = (np.mgrid[0:n, 0:n] + 0.5) / n - 0.5
    d, a = np.hypot(x, y), np.arctan2(y, x)
    ring = (d < 0.44) & (d > 0.39)
    star = d < 0.1 + 0.2 * np.abs(np.cos(a * p["logo"]["points"] / 2)) ** 7
    base = (np.abs(y - 0.3) < 0.018) & (np.abs(x) < 0.2)
    mark = (ring | star | base).astype(float).reshape(600, 2, 600, 2).mean((1, 3))
    return np.repeat((255 * (1 - mark))[:, :, None], 3, 2)


# ------------------------------------------------------------------ writing XCF


def write(layers: list, path: str, size=(W, H)) -> None:
    """Version 11 of the format, zlib tiles. A layer: name, pixels (RGBA), x, y, opacity, mode, mask, text, group, path."""
    out = bytearray(b"gimp xcf v011\0" + struct.pack(">4I", *size, 0, 150))

    def prop(kind: int, blob: bytes) -> bytes:
        return struct.pack(">2I", kind, len(blob)) + blob

    def text(v: str) -> bytes:
        raw = v.encode() + b"\0"
        return struct.pack(">I", len(raw)) + raw

    def tiles(q) -> int:
        """Writes a hierarchy and returns where it starts."""
        h, w, n = q.shape
        places = []
        for y in range(0, h, 64):
            for x in range(0, w, 64):
                places.append(len(out))
                out.extend(zlib.compress(q[y : y + 64, x : x + 64].tobytes(), 1))
        level = len(out)
        out.extend(struct.pack(">2I", w, h) + b"".join(struct.pack(">Q", v) for v in places) + bytes(8))
        top = len(out)
        out.extend(struct.pack(">3I", w, h, n) + struct.pack(">2Q", level, 0))
        return top

    out += prop(17, b"\2") + struct.pack(">2I", 0, 0)
    table = len(out)
    out += bytes(8 * (len(layers) + 1) + 8)
    codes = {"normal": 28, "multiply": 30, "screen": 31, "pass through": 61}
    for i, one in enumerate(layers):
        q = one["pixels"].astype(np.uint8)
        pixels, mask = tiles(q), 0
        if one.get("mask") is not None:
            plane = tiles(one["mask"].astype(np.uint8)[:, :, None])
            mask = len(out)
            out += (
                struct.pack(">2I", q.shape[1], q.shape[0])
                + text(one["name"] + " mask")
                + struct.pack(">2I", 0, 0)
                + struct.pack(">Q", plane)
            )
        place = len(out)
        out[table + 8 * i : table + 8 * i + 8] = struct.pack(">Q", place)
        out += struct.pack(">3I", q.shape[1], q.shape[0], 1) + text(one["name"])
        out += (
            prop(33, struct.pack(">f", one.get("opacity", 1)))
            + prop(8, struct.pack(">I", one.get("visible", 1)))
            + prop(15, struct.pack(">2i", one.get("x", 0), one.get("y", 0)))
            + prop(7, struct.pack(">I", codes[one.get("mode", "normal")]))
        )
        if mask:
            out += prop(11, struct.pack(">I", 1))
        if one.get("group"):
            out += prop(29, b"")
        if len(one.get("path") or []) > 1:  # as GIMP does
            out += prop(30, struct.pack(f">{len(one['path'])}I", *one["path"]))
        if one.get("text"):
            raw = one["text"].encode() + b"\0"
            out += prop(21, text("gimp-text-layer") + struct.pack(">2I", 1, len(raw)) + raw)
        out += struct.pack(">2I", 0, 0) + struct.pack(">2Q", pixels, mask)
    open(path, "wb").write(out)


def full(colour, alpha=255):
    q = np.empty((H, W, 4))
    q[:, :, :3], q[:, :, 3] = colour, alpha
    return q


if what == "pictures":
    save(landscape(), "/out/landscape.jpg")
    save(light(), "/out/light.png")
    save(logo(), "/out/logo.png")


def raw(path: str, kind: str, size: str = ""):
    n = {"rgb24": 3, "gray": 1, "rgba": 4}[kind]
    probe = (
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .split(",")
    )
    w, h = map(int, size.split("x")) if size else (int(probe[0]), int(probe[1]))
    scale = ["-vf", f"scale={w}:{h}:flags=bicubic"] if size else []
    data = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, *scale, "-pix_fmt", kind, "-f", "rawvideo", "-"], capture_output=True
    ).stdout
    return np.frombuffer(data, np.uint8).reshape(h, w, n).astype(float)


def blur(v, sigma: float):
    reach = int(sigma * 3) + 1
    k = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    k /= k.sum()
    for axis in (0, 1):
        v = np.apply_along_axis(lambda line: np.convolve(np.pad(line, reach, "edge"), k, "valid"), axis, v)
    return v


def words(text: str, font: str, size: float):
    """Letters as an alpha plane cut to their ink, drawn by Inkscape."""
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="200"><text x="20" y="130" style="font-family:'{font}';font-size:{size}px">{text}</text></svg>"""
    open("/tmp/t.svg", "w").write(svg)
    subprocess.run(
        ["inkscape", "/tmp/t.svg", "--export-type=png", "--export-area-page", "-o", "/tmp/t.png"], capture_output=True
    )
    a = raw("/tmp/t.png", "rgba")[:, :, 3]
    ys, xs = np.nonzero(a > 60)
    return a[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]


def reference() -> list:
    q, land, shade, s, b = p["product"], p["landscape"], p["shade"], p["shadow"], p["button"]
    y, x = np.mgrid[0:H, 0:W] + 0.5
    back = raw("/in/landscape.jpg", "rgb24", "1600x1000")[:, ::-1]
    back = np.stack([blur(back[:, :, c], land["blur"]) for c in range(3)], 2)
    fade = 255 * np.clip(1 - (x if p["left"] else W - x) / shade["end"], 0, 1)
    dark = np.hypot((x - s["x"]) / (s["width"] / 2), (y - q["foot"] + 8) / (s["height"] / 2)) <= 1
    scale = q["height"] / q["tall"]
    w, h = round(900 * scale), round(1100 * scale)
    photo = np.concatenate([raw("/in/product.jpg", "rgb24", f"{w}x{h}"), np.full((h, w, 1), 255.0)], 2)
    cut = raw("/in/alpha.png", "gray", f"{w}x{h}")[:, :, 0]
    glow = np.concatenate([raw("/in/light.png", "rgb24"), np.full((H, W, 1), 255.0)], 2)
    cream = rgb(p["cream"])

    def coloured(a, colour):
        return np.concatenate([np.broadcast_to(colour, (*a.shape, 3)), a[:, :, None]], 2)

    def text_layer(name: str, one: dict, font: str, spot, path) -> dict:
        a = words(one["text"], font, one["size"])
        at = spot(a)
        info = f'(text "{one["text"]}")\n(font "{font}")\n(font-size {one["size"]:.6f})\n(font-size-unit pixels)\n(color (color-rgb 1 1 1))\n'
        return {
            "name": name,
            "pixels": coloured(a, cream),
            "x": round(at[0]),
            "y": round(at[1]),
            "text": info,
            "path": path,
        }

    cx, cy = (
        np.clip(x, b["x"] + b["radius"], b["x"] + b["width"] - b["radius"]),
        np.clip(y, b["y"] + b["radius"], b["y"] + b["height"] - b["radius"]),
    )
    button = 255.0 * (np.hypot(x - cx, y - cy) <= b["radius"])
    n = p["logo"]["height"]
    mark = 255 - raw("/in/logo.png", "gray")[:, :, 0]
    ys, xs = np.nonzero(mark > 127)
    mark = mark[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    mark = mark[(np.arange(n) * mark.shape[0] / n).astype(int)][:, (np.arange(n) * mark.shape[1] / n).astype(int)]
    place = lambda one: lambda a: (one["x"], one["y"])
    middle = lambda a: (b["x"] + (b["width"] - a.shape[1]) / 2, b["y"] + (b["height"] - a.shape[0]) / 2)
    serif, sans = "Noto Serif Display", "Noto Sans Display"
    return [
        {"name": "Logo", "pixels": coloured(mark, cream), "x": p["logo"]["x"], "y": p["logo"]["y"], "path": [0]},
        {"name": "Text", "pixels": np.zeros((H, W, 4)), "group": True, "path": [1]},
        text_layer("Headline", p["headline"], serif, place(p["headline"]), [1, 0]),
        text_layer("Subline", p["subline"], sans, place(p["subline"]), [1, 1]),
        text_layer("Button text", b, sans, middle, [1, 2]),
        {"name": "Button", "pixels": coloured(button, rgb(b["colour"])), "path": [1, 3]},
        {"name": "Glow", "pixels": glow, "mode": "screen", "opacity": p["glow"]["opacity"] / 100, "path": [2]},
        {
            "name": "Product",
            "pixels": photo,
            "x": round(q["x"] - q["centre"] * scale),
            "y": round(q["foot"] - q["low"] * scale),
            "mask": cut,
            "path": [3],
        },
        {
            "name": "Shadow",
            "pixels": coloured(blur(255.0 * dark, s["blur"]), np.zeros(3)),
            "mode": "multiply",
            "opacity": s["opacity"] / 100,
            "path": [4],
        },
        {
            "name": "Shade",
            "pixels": full(rgb(shade["colour"])),
            "mask": fade,
            "opacity": shade["opacity"] / 100,
            "path": [5],
        },
        {
            "name": "Background",
            "pixels": np.concatenate([back, np.full((1000, W, 1), 255.0)], 2),
            "y": -land["shift"],
            "path": [6],
        },
    ]


if what == "reference":
    write(reference(), "/out/banner.xcf")
if what == "exports":  # of a picture that is put together already
    q = raw("/in/flat.png", "rgb24")
    save(q, "/out/banner.webp")
    save(q.reshape(450, 2, 800, 2, 3).mean((1, 3)), "/out/banner-small.png")
if what == "damage":  # reads a file of GIMP and writes it again with the changes that /in/do.py makes
    source = open("/in/read.py").read()
    space: dict = {}
    exec(compile(source[: source.index("image = File()")], "read", "exec"), space)  # noqa: S102 - our own reader, up to where it starts
    image = space["File"]()
    L = {one["name"]: one for one in image.layers}
    for one in image.layers:
        one["pixels"] = space["rgba"](one).astype(float)
        one["mode"] = "normal" if one["mode"] not in ("multiply", "screen", "pass through") else one["mode"]
    exec(open("/in/do.py").read(), {"L": L, "np": np, "image": image, "layers": image.layers, "p": p, "W": W, "H": H})  # noqa: S102
    write(image.layers, "/out/banner.xcf", (image.width, image.height))
