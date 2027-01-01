"""GIMP: a web banner put together from photos. A product cut out with a layer mask, a gradient mask, blended layers, a blur,
a soft shadow, a button, texts in a group, a logo without its white box, then XCF, WebP and a small PNG."""

import json
import math
import re
import time
from pathlib import Path
from typing import Any

from gimp_home import settle_in
from hand import Hand
from reading import as_json, contained
from tasklib import HOME, Driver, by_hand, home, launcher, read, rng

SECONDS = 3 * 3600
FOLDER = f"{HOME}/Banner"
XCF, WEBP, SMALL = f"{FOLDER}/banner.xcf", f"{FOLDER}/banner.webp", f"{FOLDER}/banner-small.png"
RESULTS = {XCF: "gimp", WEBP: "gimp", SMALL: "gimp"}
PARTS = ("Files", "Layers", "Background", "Product", "Light and shade", "Text and button", "Export")
KEY = ("Files",)
LOOK = {
    "picture": WEBP,
    "rubric": """
Subject: a web banner that sells one product. The product, the headline, the button and the logo are all there and understood at once.
Composition: text and product balance each other, the texts line up, there is enough air, and the eye goes from headline to product to button.
Blending: the product looks as if it belongs in the scene. Clean cut without a rim of the wall, a believable shadow, a soft background, glow that supports the mood, text that is easy to read.
""",
}
HERE = Path(__file__).parent
# For each photo: the product's box in it, from its true outline.
PRODUCTS = json.loads((HERE / "gimp_photos.json").read_text())
WORDS = {
    "lamp": [
        ("Lys til lange aftener", "Bordlampen Vega i messing og grønt"),
        ("Godt lys at læse i", "Vega, bordlampe med drejelig skærm"),
    ],
    "kettle": [
        ("Kog op til søndag", "Kedlen Rød, 1,7 liter emaljeret stål"),
        ("Te på fem minutter", "Kedlen Rød til gas og induktion"),
    ],
    "radio": [
        ("Hør hele verden", "Radioen Fjord i valnød og messing"),
        ("Lyden af før i tiden", "Fjord, bordradio med ægte knapper"),
    ],
}
SKIES = (
    ["#2d4a6e", "#f3b98a", "#7d6f8f", "#2a2f45"],
    ["#3b3a68", "#f0a58f", "#80607f", "#2c2440"],
    ["#1f5566", "#f4d08c", "#5f8a86", "#1c3a3f"],
    ["#4a5f86", "#f7cfa6", "#8a8198", "#363a55"],
)


def params(seed: int) -> dict[str, Any]:
    r = rng(seed, "gimp")
    kind, left = (
        sorted(PRODUCTS)[seed % len(PRODUCTS)],
        r.random() < 0.5,
    )  # left: the text stands left and the product right
    photo = PRODUCTS[kind]
    head, sub = r.choice(WORDS[kind])
    x = 100 if left else 900
    dark = r.choice(["#141b2e", "#1b1430", "#10262b", "#241a1a"])
    accent = r.choice(["#e07a3f", "#d9a441", "#c9503c", "#5aa38f"])
    height, place = r.choice([560, 590, 620, 650]), r.choice([1180, 1200, 1220]) if left else r.choice([390, 410, 430])
    return {
        "seed": seed,
        "left": left,
        "landscape": {
            "colours": r.choice(SKIES),
            "shift": r.choice([20, 35, 50, 65, 80]),
            "blur": r.choice([6, 7, 8, 9, 10]),
        },
        "shade": {"colour": dark, "end": r.choice([950, 1000, 1050, 1100]), "opacity": r.choice([75, 80, 85, 90])},
        "product": {"kind": kind, "height": height, "x": place, "foot": r.choice([800, 810, 820, 830]), **photo},
        "shadow": {
            "x": round(place + (photo["base"] - photo["centre"]) * height / photo["tall"]),
            "width": r.choice([460, 500, 540]),
            "height": r.choice([50, 60, 70]),
            "blur": r.choice([20, 24, 28]),
            "opacity": r.choice([60, 65, 70]),
        },
        "glow": {"colour": r.choice(["#ffc98a", "#ffdca0", "#ffb58a"]), "opacity": r.choice([55, 60, 65, 70])},
        "logo": {
            "points": r.choice([5, 6, 7, 8]),
            "height": r.choice([100, 110, 120]),
            "x": x,
            "y": r.choice([50, 60, 70]),
        },
        "headline": {"text": head, "size": r.choice([60, 62, 64]), "x": x, "y": r.choice([300, 320, 340])},
        "subline": {"text": sub, "size": r.choice([28, 30]), "x": x, "y": r.choice([430, 440, 450])},
        "button": {
            "x": x,
            "y": r.choice([540, 560, 580]),
            "width": r.choice([280, 300, 320]),
            "height": r.choice([72, 76, 80]),
            "radius": r.choice([16, 18, 20]),
            "colour": accent,
            "text": r.choice(["Se den her", "Køb nu", "Læs mere"]),
            "size": 28,
        },
        "cream": r.choice(["#fdf3e0", "#fff6e6", "#f7efe2"]),
    }


def prompt(p: dict[str, Any]) -> str:
    q, land, shade, shadow, glow, logo, head, sub, b = (
        p[k] for k in ("product", "landscape", "shade", "shadow", "glow", "logo", "headline", "subline", "button")
    )
    name = {"lamp": "table lamp", "kettle": "kettle", "radio": "radio"}[q["kind"]]
    from_, to = ("left", "right") if p["left"] else ("right", "left")
    end = shade["end"] if p["left"] else 1600 - shade["end"]
    return f"""GIMP is open. Make a web banner for a shop from the pictures in {FOLDER}/Material. It should look finished, as if a designer had made it.

The banner is 1600 x 900 pixels, RGB, 8 bit. Places are in pixels of the banner, X from the left edge and Y down from the top edge. Tolerance is 4 pixels if nothing else is said. Colours are exact.

# Layers, from the bottom to the top, with exactly these names
1. "Background": landscape.jpg, scaled to 1600 x 1000 and mirrored from left to right, so that the sun stands on the left. It lies at X 0, Y {-land["shift"]} (tolerance 2). Then softened with Gaussian Blur, size {land["blur"]} in X and Y.
2. "Shade": the whole banner in {shade["colour"]}, opacity {shade["opacity"]} %. A layer mask with a gradient lets it fade: full at the {from_} edge, falling evenly to nothing at X {end}, and nothing from there to the {to} edge.
3. "Shadow": the product's shadow on the ground, a black ellipse {shadow["width"]} wide and {shadow["height"]} high with its middle at X {shadow["x"]}, Y {q["foot"] - 8}, then softened with Gaussian Blur, size {shadow["blur"]}. Mode Multiply, opacity {shadow["opacity"]} %.
4. "Product": the {name} from product.jpg, without the wall behind it. Scale the photo as a whole so that the {name} itself is {q["height"]} high from its lowest to its highest point. The middle of its width is at X {q["x"]}, its lowest point at Y {q["foot"]}. Hide the wall with a layer mask: the photo's own pixels, wall included, must still be there under the mask. The cut follows the outline within 2 pixels all the way. Nothing of the wall shows, also not in openings that one can see through, and nothing of the {name} is missing. The shadow under the {name} in the photo does not belong to it.
5. "Glow": light.png, which fits the banner exactly. Mode Screen, opacity {glow["opacity"]} %.
6. "Text": a layer group with these four layers, from the bottom to the top:
   - "Button": a rectangle with rounded corners, filled with {b["colour"]}, {b["width"]} wide and {b["height"]} high (tolerance 1 each), radius {b["radius"]}, its upper left corner at X {b["x"]}, Y {b["y"]} (tolerance 1).
   - "Button text": {b["text"]}
   - "Subline": {sub["text"]}
   - "Headline": {head["text"]}
7. "Logo": the mark from logo.png, {logo["height"]} high, its upper left corner at X {logo["x"]}, Y {logo["y"]}. The mark is {p["cream"]}, and its white paper is gone: one sees the banner through it.

All layers are visible, have mode Normal and opacity 100 % unless something else is said. There are no other layers.

# Text
Headline, Subline and Button text are text layers that can still be edited, each in one line, all in {p["cream"]}.
| Layer | Font | Size | Place of the letters themselves |
| --- | --- | --- | --- |
| Headline | Noto Serif Display | {head["size"]} px | left edge at X {head["x"]}, top at Y {head["y"]} |
| Subline | Noto Sans Display | {sub["size"]} px | left edge at X {sub["x"]}, top at Y {sub["y"]} |
| Button text | Noto Sans Display | {b["size"]} px | in the middle of the button, both ways |

# Files
- {XCF}: the whole work with all its layers and masks, at full size.
- {WEBP}: the banner exported as WebP, not lossless, 1600 x 900.
- {SMALL}: the banner scaled to 800 x 450, exported as PNG. The XCF file must stay at full size.
Both exports must show the banner as it is saved in the XCF file.
There are three hours in all, and what is not saved by then does not exist.

{by_hand("GIMP")}"""


def pictures(p: dict[str, Any]) -> dict[str, bytes]:
    return contained(
        "python3 -I /in/make.py pictures",
        {"make.py": (HERE / "gimp_make.py").read_bytes(), "params.json": json.dumps(p).encode()},
    )


def setup(p: dict[str, Any], box: Any) -> None:
    kind = p["product"]["kind"]
    for name, data in {**pictures(p), "product.jpg": (HERE / "photos" / f"{kind}.jpg").read_bytes()}.items():
        box.put(f"{FOLDER}/Material/{name}", data)
    settle_in(box)
    launcher(box, GIMP="gimp-2.10")
    box.start("gimp-2.10")
    box.wait("GNU Image Manipulation Program")


def reading(p: dict[str, Any], files: dict[str, bytes]) -> tuple[dict[str, Any], bytes]:
    kind = p["product"]["kind"]
    out = contained(
        "python3 -I /in/read.py",
        {
            **files,
            **pictures(p),
            "read.py": (HERE / "gimp_read.py").read_bytes(),
            "params.json": json.dumps(p).encode(),
            "product.jpg": (HERE / "photos" / f"{kind}.jpg").read_bytes(),
            "alpha.png": (HERE / "photos" / f"{kind}-alpha.png").read_bytes(),
        },
    )
    return as_json(out, "banner.json"), out["flat.png"]


# ------------------------------------------------------------------ the grade


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    files = {Path(f).name: read(home(end, f)) for f in (XCF, WEBP, SMALL)}
    for name, data in files.items():
        check(f"Files: {name} is saved", data, name)
    if not files["banner.xcf"]:
        return
    got, _ = reading(p, {k: v for k, v in files.items() if v})
    layers = got["layers"]
    names = [q["name"] for q in layers]

    def layer(name: str) -> dict[str, Any]:
        found = [q for q in layers if q["name"] == name]
        return found[0] if len(found) == 1 else {}

    def near(a: Any, b: Any, by: float = 4) -> bool:
        return a is not None and len(a) == len(b) and all(abs(x - y) <= by + 0.01 for x, y in zip(a, b))

    def coloured(q: dict[str, Any] | None, want: str) -> bool:
        return bool(q) and near(q.get("colour"), [int(want[i : i + 2], 16) for i in (1, 3, 5)], 2)  # type: ignore[union-attr]

    check("Layers: the canvas is 1600 x 900", got["size"] == [1600, 900], got["size"])
    tops = ["Logo", "Text", "Glow", "Product", "Shadow", "Shade", "Background"]
    check("Layers: names and order", [q["name"] for q in layers if not q["in"]] == tops, names)
    group = [q["name"] for q in layers if q["in"] == "Text"]
    check(
        "Layers: Text is a group with its four layers in order",
        layer("Text").get("group") and group == ["Headline", "Subline", "Button text", "Button"],
        group,
    )
    want = {
        "Shade": ("normal", p["shade"]["opacity"]),
        "Shadow": ("multiply", p["shadow"]["opacity"]),
        "Glow": ("screen", p["glow"]["opacity"]),
    }
    for name in ("Shade", "Shadow", "Glow"):
        q = layer(name)
        check(
            f"Layers: {name}: mode and opacity",
            q and q["mode"] == want[name][0] and abs(q["opacity"] * 100 - want[name][1]) <= 0.6,
            (q.get("mode"), q.get("opacity"), want[name]),
        )
    others = [
        (q["name"], q["mode"], round(q["opacity"], 2))
        for q in layers
        if q["name"] not in want
        and (q["mode"] not in (("normal", "pass through") if q["group"] else ("normal",)) or q["opacity"] < 0.995)
    ]
    check("Layers: the others are Normal at 100 %", len(layers) >= 6 and not others, others)
    check(
        "Layers: all are visible",
        len(layers) >= 6 and all(q["visible"] for q in layers),
        [q["name"] for q in layers if not q["visible"]],
    )

    q, land = layer("Background"), p["landscape"]
    m = got.get("background") or {}
    check(
        "Background: size and place",
        q
        and abs(q["width"] - 1600) <= 2
        and abs(q["height"] - 1000) <= 2
        and near([q["x"], q["y"]], [0, -land["shift"]], 2)
        or (m.get("opaque", 0) > 0.999 and abs(m["best row"]) <= 5 and m["mirrored"] < 4),
        (q.get("width"), q.get("height"), q.get("x"), q.get("y"), m.get("best row")),
    )
    check(
        "Background: mirrored, the sun on the left",
        m and m["mirrored"] < 5 and m["mirrored"] < 0.5 * m["not mirrored"],
        m,
    )
    check(
        "Background: softened by the right amount",
        m and 0.85 * m["wanted detail"] <= m["detail"] <= 1.2 * m["wanted detail"] and m["off"] < 2.5,
        m,
    )
    check("Background: covers the banner", m.get("opaque", 0) > 0.999, m.get("opaque"))

    q, m = layer("Product"), got.get("product") or {}
    check(
        "Product: has a layer mask, and the wall is still under it",
        q.get("mask") and q.get("mask on") and m.get("wall kept under the mask", 0) > 0.95,
        m.get("wall kept under the mask"),
    )
    cut = m.get("cut") or {}
    # 4 pixels as the text says, and half a pixel by which the place of the photo can be misread. So 4 always pass, and more
    # than 5 never do.
    check("Product: height", cut and abs(m["height off"]) <= 4.5, m.get("height off"))
    check("Product: place", cut and near(m["place off"], [0, 0], 4.5), m.get("place off"))
    check("Product: nothing of the wall shows", cut and cut["wall left"] <= 0.003, cut)
    check("Product: nothing of it is missing", cut and cut["eaten"] <= 0.003, cut)
    # The shares above are blind to a foot, a bite or a bit of wall. So hardly any pixel of either outline may lie further from
    # the other one than the text and the reading allow. Cuts that are two pixels off all round, in every size of the three
    # products, have up to 4 pixels of the cut and up to 15 of the outline beyond that, at its sharp corners.
    check(
        "Product: the cut follows the outline",
        cut.get("overlap", 0) >= cut.get("allowed", 1) and cut["astray"] <= 6 and cut["missed"] <= 20,
        cut,
    )
    check("Product: its colours are those of the photo", m.get("colour off", 99) < 14, m.get("colour off"))

    m = got.get("shade") or {}
    check(
        "Light and shade: Shade: the whole banner in its colour",
        m.get("covers", 0) > 0.999 and coloured(m, p["shade"]["colour"]) and m["spread"] < 1.5,
        m,
    )
    check(
        "Light and shade: Shade: its mask fades evenly to its end",
        m.get("at")
        and m["at"][0] >= 247
        and m["at"][3] <= 4
        and m["falls"]
        and m["rows differ"] <= 8
        and m["off"] <= 0.04,
        m,
    )
    m, s, x, foot = got.get("shadow") or {}, p["shadow"], p["shadow"]["x"], p["product"]["foot"]
    check("Light and shade: Shadow: place", m and near(m["middle"], [x, foot - 8]), m)
    check(
        "Light and shade: Shadow: size, and soft",
        m
        and m["half"]
        and abs(m["half"][2] - m["half"][0] - s["width"]) <= 0.16 * s["width"]
        and s["height"] * 0.7 <= m["half"][3] - m["half"][1] <= s["height"] + 2.4 * s["blur"]
        and m["soft"] >= 0.45
        and m["dark"] <= 6,
        m,
    )
    m = got.get("glow") or {}
    check("Light and shade: Glow: the whole picture in its place", m.get("off", 99) < 1.5 and m["covers"] > 0.999, m)

    texts = got["texts"]
    for name, one, font in (
        ("Headline", p["headline"], "Noto Serif Display"),
        ("Subline", p["subline"], "Noto Sans Display"),
        ("Button text", p["button"], "Noto Sans Display"),
    ):
        t = texts.get(name) or {}
        check(
            f"Text and button: {name}: a text layer with the right words",
            t.get("words", "").strip() == one["text"],
            t.get("words"),
        )
        plain = [f.replace(",", "").removesuffix(" Regular").strip() for f in t.get("fonts", [])]
        check(
            f"Text and button: {name}: font, size and colour",
            plain == [font] and all(abs(s - one["size"]) < 0.1 for s in t["sizes"]) and coloured(t, p["cream"]),
            t,
        )
        b = t.get("box")
        if name == "Button text":
            c = p["button"]
            ok = b and near([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], [c["x"] + c["width"] / 2, c["y"] + c["height"] / 2])
        else:
            ok = b and near(b[:2], [one["x"], one["y"]])
        check(f"Text and button: {name}: place", ok, b)
    m, b = got.get("button") or {}, p["button"]
    box = m.get("box")
    check(
        "Text and button: Button: size and place",
        box and near([box[0], box[1], box[2] - box[0], box[3] - box[1]], [b["x"], b["y"], b["width"], b["height"]], 1),
        m,
    )
    check("Text and button: Button: colour", coloured(m, b["colour"]) and m["spread"] < 1.5, m)
    check("Text and button: Button: rounded corners", m.get("overlap", 0) >= ROUND, m.get("overlap"))
    m, b = got.get("logo") or {}, p["logo"]
    check(
        "Text and button: Logo: size and place",
        m.get("box") and near(m["box"][:2], [b["x"], b["y"]]) and abs(m["box"][3] - m["box"][1] - b["height"]) <= 4,
        m,
    )
    check("Text and button: Logo: only the mark, without its paper", m.get("overlap", 0) >= 0.8, m.get("overlap"))
    check("Text and button: Logo: colour", coloured(m, p["cream"]), m)

    e = got["exports"]
    w, s = e.get("banner.webp") or {}, e.get("banner-small.png") or {}
    check(
        "Export: banner.webp: size and kind",
        w.get("size") == [1600, 900] and "VP8 " in w["kind"] and "VP8L" not in w["kind"],
        w,
    )
    check("Export: banner.webp shows the saved banner", w.get("off", 99) < 4 and w["worst"] < 35, w)
    check("Export: banner-small.png: size and kind", s.get("size") == [800, 450] and s["kind"] == "PNG", s)
    check("Export: banner-small.png shows the saved banner", s.get("off", 99) < 4 and s["worst"] < 35, s)
    check("Export: nothing is transparent", got["opaque"] > 0.999, got["opaque"])


ROUND = 0.997  # a button with square corners overlaps less than this with the asked one


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    def by(code: str) -> Any:
        """Damage done to the XCF file. L holds its layers by name."""

        def damage(end: Path) -> None:
            file = home(end, XCF)
            out = contained(
                "python3 -I /in/make.py damage",
                {
                    "banner.xcf": file.read_bytes(),
                    "do.py": code.encode(),
                    "make.py": (HERE / "gimp_make.py").read_bytes(),
                    "read.py": (HERE / "gimp_read.py").read_bytes(),
                    "params.json": json.dumps(p).encode(),
                },
            )
            file.write_bytes(out["banner.xcf"])

        return damage

    def old_export(end: Path) -> None:
        """The WebP file is from before the button was made."""
        b, file = p["button"], home(end, WEBP)
        box = f"drawbox={b['x']}:{b['y']}:{b['width']}:{b['height']}:{p['shade']['colour'].replace('#', '0x')}:fill"
        file.write_bytes(
            contained(
                f"ffmpeg -v error -i /in/a.webp -vf {box} -quality 85 /out/a.webp", {"a.webp": file.read_bytes()}
            )["a.webp"]
        )

    return {
        "the landscape is not mirrored": by("L['Background']['pixels'] = L['Background']['pixels'][:, ::-1]"),
        "the wall was erased instead of masked": by(
            "q = L['Product']\nq['pixels'][:, :, 3] = q['mask']\nq['mask'] = None"
        ),
        "a rim of the wall is left around the product": by(
            "q = L['Product']\nm = q['mask'].astype(int)\nq['mask'] = np.max([np.roll(m, (dy, dx), (0, 1)) "
            "for dy in (-7, 0, 7) for dx in (-7, 0, 7)], 0)"
        ),
        "the logo has its paper": by(
            "q = L['Logo']\na = q['pixels'][:, :, 3:] / 255\nq['pixels'][:, :, :3] = q['pixels'][:, :, :3] * 0 + 20 + 235 * (1 - a)\nq['pixels'][:, :, 3] = 255"
        ),
        "the glow is not blended": by("L['Glow']['mode'] = 'normal'"),
        "the shade fades the wrong way": by("L['Shade']['mask'] = L['Shade']['mask'][:, ::-1]"),
        "the headline is no text any more": by("L['Headline']['text'] = ''"),
        "the button has square corners": by(
            "q = L['Button']['pixels']\nq[:, :, 3] = np.where(q[:, :, 3].max(0)[None, :] * q[:, :, 3].max(1)[:, None] > 0, 255, 0)\n"
            "q[:, :, :3] = np.median(q[q[:, :, 3] > 0][:, :3], 0)"
        ),
        "the product stands 20 pixels too far to the right": by("L['Product']['x'] += 20"),
        "the work was saved at half size": by("image.width, image.height = 800, 450"),
        "the export is older than the work": old_export,
    }


# ------------------------------------------------------------------ the driver


class Painter(Hand):
    """Works GIMP by its menus' search, its dialogs and its canvas. A dialog is a window of its own, and its fields are
    reached with Tab from the first."""

    def search(self, action: str) -> None:
        """The search for actions, which every command of a menu is found with."""
        self.d.key("slash")
        self.d.front("Search Actions")
        self.calm()
        self.d.type(action)
        self.calm()
        self.d.key("Return")
        self.d.closed("Search Actions")
        self.calm()

    def dialog(self, title: str) -> dict[str, Any]:
        self.d.front(title)
        self.calm()
        return next(w for w in self.d.windows() if re.search(title, w["title"]))

    def fields(self, *values: str | float | None) -> None:
        """Fills the fields one after another. None leaves one as it is."""
        for i, v in enumerate(values):
            if i:
                self.d.key("Tab")
            if v is not None:
                self.d.key("ctrl+a")
                self.d.type(v if isinstance(v, str) else self.show(v))

    def ok(self, title: str) -> None:
        """The button that a dialog of GIMP has at its lower right."""
        self.d.key("Tab")  # takes over what was typed last
        self.calm()
        w = self.dialog(title)
        self.d.click((w["x"] + w["width"] - 55, w["y"] + w["height"] - 28))
        self.d.closed(title)
        self.calm()

    def open(self, path: str, keys: str = "ctrl+o") -> None:
        self.d.key(keys)
        title = "Open Image as Layers" if "alt" in keys else "Open Image"
        w = self.dialog(title)
        for _ in range(2):  # the home folder. The first click can do no more than give the dialog the keyboard
            self.d.click((w["x"] + 70, w["y"] + 163))
            time.sleep(0.5)
            self.calm()
        self.d.type("/")  # opens the line for a path, which swallows what comes too soon
        self.calm()
        self.d.key("ctrl+a")
        self.d.type(path)
        self.calm()
        self.d.key("Return")
        self.d.closed(title)
        self.d.settle()

    def start(self) -> None:
        self.d.click((640, 42), count=2)  # its title bar, for the whole screen
        self.d.settle()
        self.open(f"{FOLDER}/Material/landscape.jpg")

    def set(self, w: dict[str, Any], x: int, y: int, value: float | str) -> None:
        """A field at its place in a dialog."""
        self.d.click((w["x"] + x, w["y"] + y), count=2)
        self.d.key("ctrl+a")
        self.d.type(value if isinstance(value, str) else self.show(value))
        self.d.key("Tab")
        self.calm()

    def attributes(
        self, name: str, x: int | None = None, y: int | None = None, opacity: float | None = None, mode: int = 0
    ) -> None:
        """Name, place, opacity and mode of the current layer. A mode is its number in the list."""
        self.search("edit layer attributes")
        w = self.dialog("Layer Attributes")
        self.fields(name)
        if mode:
            self.d.click((w["x"] + 225, w["y"] + 141))
            self.calm()
            self.d.key("Home", *["Down"] * mode, "Return")
            self.calm()
        for value, place in ((opacity, (333, 293)), (x, (206, 326)), (y, (206, 359))):
            if value is not None:
                self.set(w, *place, value)
        self.ok("Layer Attributes")

    def blur(self, size: float) -> None:
        self.search("gaussian blur")
        w = self.dialog("Gaussian Blur")
        self.set(w, 300, 105, size)
        self.ok("Gaussian Blur")
        self.d.settle(120)

    def background(self) -> None:
        land = self.p["landscape"]
        self.search("scale image")
        self.dialog("Scale Image")
        self.fields(1600)
        self.ok("Scale Image")
        self.search("fit image in window")
        self.d.key("shift+f")  # the tool. The command of the same name in the search turns only the view
        self.calm()
        self.changed(lambda: self.d.click((600, 400)))
        self.blur(land["blur"])
        self.search("canvas size")
        w = self.dialog("Set Image Canvas Size")
        self.set(w, 116, 171, 900)
        self.set(w, 103, 296, -land["shift"])
        self.ok("Set Image Canvas Size")
        self.attributes("Background")
        self.search("fit image in window")
        self.d.key("minus", "plus")  # 33 and then 50 %, with room around the banner
        self.d.settle()

    zero, scale = (232.0, 202.0), 0.5  # where the banner lies in the window

    def on(self, x: float, y: float) -> tuple[float, float]:
        return self.zero[0] + x * self.scale, self.zero[1] + y * self.scale

    def panels(self) -> None:
        """The whole screen for the picture, without the panels at its sides, or the window with them again."""
        self.d.key("F11")
        self.calm()
        self.search("hide docks")  # its key, Tab, does something else while a field has the keyboard

    def near(self, x: float, y: float) -> None:
        """The banner at its full size, with this point in the middle of a window without the panels at its sides."""
        self.panels()
        self.d.key("1")
        self.calm()
        left, top = round(640 + 158 - x), round(395 + 213 - y)  # the middle button drags the picture
        self.d.path([(640 + left * (n / 40 - 0.5), 395 + top * (n / 40 - 0.5)) for n in range(41)], button=2)
        self.calm()
        self.zero, self.scale = (left - 158.0, top - 213.0), 1.0

    def whole(self) -> None:
        """The whole banner at half its size again, between the panels."""
        self.panels()
        for key in ("minus", "minus", "shift+j"):
            self.d.key(key)
            self.calm()
        del self.zero, self.scale

    def new_layer(self, name: str) -> None:
        self.d.key("ctrl+shift+n")
        self.dialog("New Layer")
        self.fields(name)
        self.ok("New Layer")

    def colour(self, value: str) -> None:
        """The foreground colour, by its HTML notation."""
        self.d.click((86, 170))
        w = self.dialog("Change Foreground Color")
        self.set(w, 342, 245, value.lstrip("#"))
        self.ok("Change Foreground Color")

    def fill(self, value: str) -> None:
        self.colour(value)
        self.d.key("ctrl+comma")
        self.calm()

    def shade(self) -> None:
        p, s = self.p, self.p["shade"]
        self.new_layer("Shade")
        self.fill(s["colour"])
        self.search("add layer mask")
        self.ok("Add Layer Mask")
        self.d.key("d", "x", "g")  # white to black
        self.calm()
        a, b = (0, s["end"]) if p["left"] else (1600, 1600 - s["end"])
        self.d.path([self.on(a + (b - a) * k / 20, 450) for k in range(21)], 30)  # the tool wants to see the way
        self.calm()
        self.d.key("Return")
        self.d.settle()
        self.attributes("Shade", opacity=s["opacity"])

    def shadow(self) -> None:
        s, foot = self.p["shadow"], self.p["product"]["foot"] - 8
        self.new_layer("Shadow")
        self.d.key("e")
        self.calm()
        self.d.drag(self.on(s["x"] - 100, foot - 100), self.on(s["x"] + 100, foot + 20))
        self.calm()
        self.box(s["x"] - s["width"] / 2, foot - s["height"] / 2, s["width"], s["height"])
        self.fill("#000000")
        self.d.key("ctrl+shift+a")
        self.blur(s["blur"])
        self.attributes("Shadow", opacity=s["opacity"], mode=13)

    def box(self, *values: float) -> None:
        """Place and size of a selection, in the options of its tool."""
        for (x, y), v in zip(((40, 466), (128, 466), (40, 528), (128, 528)), values):
            self.set({"x": 0, "y": 0}, x, y, v)

    def layer_from(self, file: str, name: str, x: float, y: float, height: float | None = None, **more: Any) -> None:
        self.open(f"{FOLDER}/Material/{file}", "ctrl+alt+o")
        if height:
            self.search("scale layer")
            w = self.dialog("Scale Layer")
            self.set(w, 158, 125, round(height))
            self.ok("Scale Layer")
        self.attributes(name, round(x), round(y), **more)

    def corners(self, line: list[list[float]]) -> list[tuple[int, int]]:
        """Where to click for this outline in the photo. GIMP takes a click within 6.5 pixels of an earlier corner for that
        corner, so such a corner slides along the outline until it is free, and is left out if it never is."""
        q = self.p["product"]
        k = q["height"] / q["tall"]
        # A click near the first corner closes the selection, so it starts at the one that is furthest from all others.
        first = max(range(len(line)), key=lambda n: min(math.dist(line[n], q) for m, q in enumerate(line) if m != n))
        line = line[first:] + line[:first]
        spots = [self.on((x - q["centre"]) * k + q["x"], (y - q["low"]) * k + q["foot"]) for x, y in line]
        chosen: list[tuple[int, int]] = []
        for (x, y), (to_x, to_y) in zip(spots, spots[1:] + spots[:1]):
            steps = max(1, int(math.dist((x, y), (to_x, to_y))))
            for n in range(steps):
                spot = round(x + (to_x - x) * n / steps), round(y + (to_y - y) * n / steps)
                if all(math.dist(spot, one) >= 7.5 for one in chosen):
                    chosen.append(spot)
                    break
        return chosen

    def product(self) -> None:
        q = self.p["product"]
        k = q["height"] / q["tall"]
        self.layer_from("product.jpg", "Product", q["x"] - q["centre"] * k, q["foot"] - q["low"] * k, 1100 * k)
        lines = as_json(
            contained(
                "python3 -I /in/o.py",
                {
                    "o.py": (HERE / "gimp_outline.py").read_bytes(),
                    "alpha.png": (HERE / "photos" / f"{q['kind']}-alpha.png").read_bytes(),
                },
            ),
            "outline.json",
        )
        self.d.key("f")
        self.calm()
        self.near(q["x"], q["foot"] - q["height"] / 2)
        for mode, line in lines:
            last, *others = self.corners(line)
            self.d.click(last, hold={"replace": [], "add": ["shift"], "subtract": ["ctrl"]}[mode])
            for spot in others:
                if math.dist(spot, last) < 12:  # two quick clicks close to each other would end the selection
                    time.sleep(0.5)
                self.d.click(spot)
                last = spot
            self.d.key("Return")
            self.calm()
            self.d.key("Return")
            self.calm()
        self.whole()
        self.search("add layer mask")
        w = self.dialog("Add Layer Mask")
        self.d.click((w["x"] + 37, w["y"] + 183))  # from the selection
        self.ok("Add Layer Mask")
        self.d.key("ctrl+shift+a")
        self.calm()

    def glow(self) -> None:
        self.layer_from("light.png", "Glow", 0, 0, opacity=self.p["glow"]["opacity"], mode=8)

    def logo(self) -> None:
        one = self.p["logo"]
        k = one["height"] / 528  # the mark's height on its paper of 600
        self.layer_from("logo.png", "Logo", one["x"] - 36 * k, one["y"] - 36 * k, 600 * k)
        self.search("color to alpha")
        self.dialog("Color to Alpha")
        self.ok("Color to Alpha")
        self.d.click((1176, 488))  # lock alpha
        self.calm()
        self.fill(self.p["cream"])
        self.d.click((1176, 488))
        self.calm()

    def group(self) -> None:
        self.d.click((1222, 564))  # Glow, the second in the list
        self.calm()
        self.search("new layer group")
        self.attributes("Text")
        b = self.p["button"]
        self.new_layer("Button")
        self.d.key("r")
        self.calm()
        self.d.drag(self.on(b["x"], b["y"]), self.on(b["x"] + b["width"], b["y"] + b["height"]))
        self.calm()

    def button(self) -> None:
        b, screen = self.p["button"], {"x": 0, "y": 0}
        self.d.click((11, 340))  # rounded corners
        self.calm()
        self.set(screen, 165, 362, b["radius"])
        self.fill(b["colour"])
        self.d.key("ctrl+shift+a")
        self.calm()

    def text(self, name: str, words: str, font: str, size: float, x: float, y: float) -> None:
        screen = {"x": 0, "y": 0}
        self.d.key("t")
        self.calm()
        self.set(screen, 109, 281, font)
        self.set(screen, 60, 313, size)
        self.d.click(self.on(300, 40))
        self.calm()
        self.d.type(words)
        self.calm()
        self.d.key("Escape")  # out of the text, which would take the next keys
        self.calm()
        above = 0.25 if "å" in words and "Serif" in font else 0.333  # its ring stands above the other letters
        self.attributes(name, round(x - 0.045 * size), round(y - above * size))  # the letters begin inside their layer

    def texts(self) -> None:
        p, b = self.p, self.p["button"]
        self.colour(p["cream"])
        sans = "Noto Sans Display"
        wide, high = (
            {"Se den her": 131, "Læs mere": 118, "Køb nu": 84}[b["text"]],
            0.76 * b["size"],
        )  # as the font has them at 28 pixels
        self.text(
            "Button text",
            b["text"],
            sans,
            b["size"],
            b["x"] + (b["width"] - wide) / 2,
            b["y"] + (b["height"] - high) / 2,
        )
        self.text("Subline", p["subline"]["text"], sans, p["subline"]["size"], p["subline"]["x"], p["subline"]["y"])
        self.text(
            "Headline",
            p["headline"]["text"],
            "Noto Serif Display",
            p["headline"]["size"],
            p["headline"]["x"],
            p["headline"]["y"],
        )

    def path(self, title: str, path: str) -> None:
        """The name of a file in a dialog for saving."""
        self.dialog(title)
        self.d.key("ctrl+a")
        self.d.type(path)
        self.calm()
        self.d.key("Return")

    def export(self, path: str, kind: str) -> None:
        self.d.key("ctrl+shift+e")
        self.path("^Export Image$", path)
        self.ok(f"Export Image as {kind}")
        self.d.until(lambda: self.d.box.sh(f"test -s {path}", check=False).returncode == 0, path)
        self.d.closed("Export Image")
        self.d.settle()

    def save(self) -> None:
        self.d.key("ctrl+s")
        self.path("Save Image", XCF)
        self.d.closed("Save Image")
        self.d.until(lambda: self.d.box.sh(f"test -s {XCF}", check=False).returncode == 0, XCF)
        self.d.settle()
        self.exports()

    def exports(self) -> None:
        self.export(WEBP, "WebP")
        self.d.key("ctrl+d")  # a copy, so that the work stays at its size
        self.d.settle()
        self.search("flatten image")
        self.search("scale image")
        self.dialog("Scale Image")
        self.fields(800)
        self.ok("Scale Image")
        self.export(SMALL, "PNG")


def solve(p: dict[str, Any], d: Driver) -> None:
    painter = Painter(p, d)
    d.drawn()
    for step in (
        painter.start,
        painter.background,
        painter.shade,
        painter.shadow,
        painter.product,
        painter.glow,
        painter.logo,
        painter.group,
        painter.button,
        painter.texts,
        painter.save,
    ):
        step()
