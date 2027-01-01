"""The verifiers of blender, inkscape and gimp against end states built without the programs' windows. A right
one passes on several seeds, and each wrong one is caught. The variants are other right ways to do the work, each beside
a wrong one that looks like it. Needs Docker, builds the image on first use, and takes about half an hour of one CPU.

    python3 -m unittest -v bench/tests/graders.py
    PART=0/4 python3 -m unittest bench/tests/graders.py Graders.test_variants_blender     # every fourth variant
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

BENCH = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BENCH), str(BENCH / "tasks")]
sys.dont_write_bytecode = True

from arms import module  # noqa: E402
from desktop import Infra  # noqa: E402
from reading import contained  # noqa: E402
from tasklib import home  # noqa: E402

SEEDS = (1, 2, 801)


def task(name: str) -> Any:
    return module(BENCH / f"tasks/task_{name}.py", f"task_{name}")


def blender(t: Any, p: dict[str, Any]) -> dict[str, bytes]:
    blend = t.made(p, "reference")
    render = b'import bpy\nbpy.context.scene.render.filepath = "/out/a.png"\nbpy.ops.render.render(write_still=True)\n'
    picture = contained(
        "blender -b --factory-startup /in/a.blend --python-exit-code 1 --python /in/r.py >/dev/null 2>&1",
        {"a.blend": blend, "r.py": render},
    )["a.png"]
    return {t.BLEND: blend, t.PNG: picture}


def inkscape(t: Any, p: dict[str, Any]) -> dict[str, bytes]:
    svg = t.reference(p)
    export = (
        f"inkscape /in/a.svg --export-area-page --export-dpi={p['dpi']} --export-type=png -o /out/a.png 2>/dev/null"
    )
    return {t.SVG: svg, t.PNG: contained(export, {"a.svg": svg})["a.png"]}


def gimp(t: Any, p: dict[str, Any]) -> dict[str, bytes]:
    kind = p["product"]["kind"]
    tools = {"make.py": (t.HERE / "gimp_make.py").read_bytes(), "params.json": json.dumps(p).encode()}
    photo = {
        "product.jpg": (t.HERE / "photos" / f"{kind}.jpg").read_bytes(),
        "alpha.png": (t.HERE / "photos" / f"{kind}-alpha.png").read_bytes(),
    }
    xcf = contained("python3 -I /in/make.py reference", {**tools, **t.pictures(p), **photo})["banner.xcf"]
    _, flat = t.reading(p, {"banner.xcf": xcf})
    out = contained("python3 -I /in/make.py exports", {**tools, "flat.png": flat})
    return {t.XCF: xcf, t.WEBP: out["banner.webp"], t.SMALL: out["banner-small.png"]}


# Right ways to do the work that are easy to refuse, and wrong ones beside them. Each is a change of a right end state.
BLENDER = """import bpy, math
from mathutils import Vector
O = bpy.data.objects
def paint(name, colour=(.1, .05, .02, 1)):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = colour
    return m
def push(by):
    a = math.radians(TURN)
    for n in ("House", "Roof", "Doorway"):
        O[n].location += Vector((math.sin(a), -math.cos(a), 0)) * by
def extra(ob, material=None, where="Extras"):
    c = bpy.data.collections.get("Extras")
    if not c:
        c = bpy.data.collections.new("Extras")
        bpy.context.scene.collection.children.link(c)
    if where != "Extras":
        inner = bpy.data.collections.new(where)
        c.children.link(inner)
        c = inner
    for old in list(ob.users_collection):
        old.objects.unlink(ob)
    c.objects.link(ob)
    if material:
        ob.data.materials.append(material)
def beam(kind, alpha):
    # a cone of light from the lamp over the boat: glass that is nearly clear, or light mixed with nothing
    lamp, hull = O["Lamp"], O["Hull"]
    a = lamp.matrix_world.translation
    long = (hull.matrix_world.translation - a).length * 1.15
    r = long * math.tan(lamp.data.spot_size / 2)
    me = bpy.data.meshes.new("Beam")
    me.from_pydata([(0, 0, 0)] + [(r * math.cos(math.tau * i / 32), r * math.sin(math.tau * i / 32), -long) for i in range(32)], [],
                   [(0, 1 + i, 1 + (i + 1) % 32) for i in range(32)])
    ob = bpy.data.objects.new("Beam", me)
    ob.matrix_world = lamp.matrix_world.copy()
    bpy.context.scene.collection.objects.link(ob)
    m = paint("Beam", (1, .9, .6, 1))
    m.blend_method, m.shadow_method = "BLEND", "NONE"
    nt = m.node_tree
    if kind == "glass":
        nt.nodes["Principled BSDF"].inputs["Alpha"].default_value = alpha
    else:
        nt.nodes.clear()
        light, clear, mix, out = (nt.nodes.new(n) for n in ("ShaderNodeEmission", "ShaderNodeBsdfTransparent", "ShaderNodeMixShader", "ShaderNodeOutputMaterial"))
        mix.inputs[0].default_value = alpha
        for x, y in ((clear.outputs[0], mix.inputs[1]), (light.outputs[0], mix.inputs[2]), (mix.outputs[0], out.inputs[0])):
            nt.links.new(x, y)
    extra(ob, m)
def mist(density):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 3))
    ob = bpy.context.object
    ob.scale = (60, 40, 14)
    m = bpy.data.materials.new("Mist")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    v, out = nt.nodes.new("ShaderNodeVolumePrincipled"), nt.nodes.new("ShaderNodeOutputMaterial")
    v.inputs["Density"].default_value = density
    nt.links.new(v.outputs[0], out.inputs["Volume"])
    extra(ob, m)
def sky(colour):
    bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = colour
def gradient(low, high):
    nt = bpy.context.scene.world.node_tree
    where, ramp = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color, ramp.color_ramp.elements[1].color = low, high
    nt.links.new(where.outputs["Window"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], nt.nodes["Background"].inputs[0])
def cutter(mode):
    O["Doorway"].data.materials.clear()
    O["Doorway"].data.materials.append(paint("Door wood"))
    O["House"].modifiers["Boolean"].material_mode = mode
"""


def reblend(t: Any, p: dict[str, Any], end: Path, code: str) -> None:
    file = home(end, t.BLEND)
    script = (
        BLENDER.replace("TURN", str(p["house"]["turn"]))
        + code
        + "\nbpy.ops.wm.save_as_mainfile(filepath='/out/s.blend', compress=True)\n"
    )
    file.write_bytes(
        contained(
            "blender -b --factory-startup /in/s.blend --python-exit-code 1 --python /in/d.py >/dev/null 2>&1",
            {"s.blend": file.read_bytes(), "d.py": script.encode()},
        )["s.blend"]
    )


def resize(t: Any, p: dict[str, Any], end: Path, width: float) -> None:
    """The first star of the Plough is drawn again, as wide as said in Inkscape's field W, its box around its place."""
    import math
    import re

    x, y = p["plough"][0]
    r = width / (2 * math.sin(math.radians(72)))
    middle = y + (r - r * math.cos(math.radians(36))) / 2
    d = (
        "M "
        + " L ".join(
            f"{x + q * math.sin(k * math.pi / 5):.4f},{middle - q * math.cos(k * math.pi / 5):.4f}"
            for k in range(10)
            for q in [r if k % 2 == 0 else r * 0.45]
        )
        + " Z"
    )
    file = home(end, t.SVG)
    text = file.read_text()
    old = next(
        m[0]
        for m in re.finditer(r'<path d="M ([-\d.]+),([-\d.]+) L[^"]*Z"', text)
        if math.dist((float(m[1]), float(m[2])), (x, y - 2.25)) < 0.01
    )
    file.write_text(text.replace(old, f'<path d="{d}"'))


def redraw(t: Any, p: dict[str, Any], end: Path, old: str, new: Any) -> None:
    import re

    file = home(end, t.SVG)
    text, times = re.subn(old, new, file.read_text())
    assert times, old
    file.write_text(text)


def begin(t: Any, p: dict[str, Any], end: Path, corner: float = 0) -> None:
    """The near hills as a closed path that starts at a point in the middle of its ridge, in relative steps with the 5 decimals that
    Inkscape writes. The rounding leaves it 0.00002 mm short of its start. With a corner the ridge bends there by that slope."""
    curves = [[list(q) for q in c] for c in t.curves(p["near"])]
    k = len(curves) // 2
    curves[k][1][1] += corner * (curves[k][1][0] - curves[k][0][0])
    here = start = curves[k][0]
    d = f"m {start[0]},{start[1]}"
    for part in (curves[k:], [[(210, 297)], [(0, 297)], [curves[0][0]]], curves[:k]):
        for c in part:
            to = c[1:] if len(c) == 4 else c
            d += (" c " if len(c) == 4 else " l ") + " ".join(f"{x - here[0]:.5f},{y - here[1]:.5f}" for x, y in to)
            here = to[-1]
    d = d[: d.rindex(",")] + f",{float(d[d.rindex(',') + 1 :]) - 2e-5:.5f}"
    redraw(t, p, end, r'(inkscape:label="Near hills" d=")[^"]*', lambda m: m[1] + d + " z")


# The right half of the button moves, and the gap is filled with the column beside it.
WIDER = """q = L['Button']['pixels']
xs = np.nonzero(q[:, :, 3].max(0) > 127)[0]
m = (xs.min() + xs.max()) // 2
q[:, m + BY:] = q[:, m:-BY].copy()
q[:, m:m + BY] = q[:, m:m + 1]"""


def repaint(t: Any, p: dict[str, Any], end: Path, code: str) -> None:
    file = home(end, t.XCF)
    file.write_bytes(
        contained(
            "python3 -I /in/make.py damage",
            {
                "banner.xcf": file.read_bytes(),
                "do.py": code.encode(),
                "make.py": (t.HERE / "gimp_make.py").read_bytes(),
                "read.py": (t.HERE / "gimp_read.py").read_bytes(),
                "params.json": json.dumps(p).encode(),
            },
        )["banner.xcf"]
    )


def retype(
    t: Any, p: dict[str, Any], end: Path, base: float, shown: float, font: str, under: str = "Noto Sans Display"
) -> None:
    """The headline as GIMP saves it after its size and font were changed on the canvas."""
    text = p["headline"]["text"]
    code = f"""one = L["Headline"]
one["text"] = one["text"].replace('(text "{text}")', '(markup "<markup><span font=\\\\"{font}\\\\"><span size=\\\\"{int(shown * 1024)}\\\\">{text}</span></span></markup>")')
one["text"] = one["text"].replace('(font "Noto Serif Display")', '(font "{under}")').replace("(font-size {p["headline"]["size"]:.6f})", "(font-size {base})")
assert "markup" in one["text"] and '(font "{under}")' in one["text"] and "(font-size {base})" in one["text"], one["text"]"""
    file = home(end, t.XCF)
    file.write_bytes(
        contained(
            "python3 -I /in/make.py damage",
            {
                "banner.xcf": file.read_bytes(),
                "do.py": code.encode(),
                "make.py": (t.HERE / "gimp_make.py").read_bytes(),
                "read.py": (t.HERE / "gimp_read.py").read_bytes(),
                "params.json": json.dumps(p).encode(),
            },
        )["banner.xcf"]
    )


def cut_out(
    t: Any,
    p: dict[str, Any],
    taller: int = 0,
    right: int = 0,
    wider: float = 0,
    patches: tuple[tuple[int, int, int, int, bool], ...] = (),
) -> bytes:
    """The banner with the product that much too tall and too far right, and its cut that many pixels too wide or too tight
    all round. A patch is a rectangle of the photo, left, top, right and bottom, that is added to the cut or taken away."""
    import io

    import numpy as np
    from PIL import Image

    q = {**p["product"], "height": p["product"]["height"] + taller, "x": p["product"]["x"] + right}
    photos = t.HERE / "photos"
    alpha = Image.open(photos / f"{q['kind']}-alpha.png").convert("L")
    a = np.array(alpha.resize((3600, 4400), Image.Resampling.BILINEAR)) > 127
    # In quarters of a pixel, a disc by turns of a plus and a square.
    for i in range(round(abs(wider) * q["tall"] / q["height"] * 4)):
        ways = [(0, 1), (0, -1), (1, 0), (-1, 0), *([(1, 1), (1, -1), (-1, 1), (-1, -1)] if i % 12 < 5 else [])]
        moved = [np.roll(a, way, (0, 1)) for way in ways]
        a = np.logical_or.reduce([a, *moved]) if wider > 0 else np.logical_and.reduce([a, *moved])
    for x1, y1, x2, y2, inside in patches:
        a[4 * y1 : 4 * y2, 4 * x1 : 4 * x2] = inside
    mask = io.BytesIO()
    Image.fromarray((a * 255).astype("uint8")).resize((900, 1100), Image.Resampling.BOX).save(mask, "PNG")
    files = {
        "make.py": (t.HERE / "gimp_make.py").read_bytes(),
        "params.json": json.dumps({**p, "product": q}).encode(),
        **t.pictures(p),
        "product.jpg": (photos / f"{q['kind']}.jpg").read_bytes(),
        "alpha.png": mask.getvalue(),
    }
    return contained("python3 -I /in/make.py reference", files)["banner.xcf"]


# Small faults that weigh next to nothing in the share of pixels: (product, rectangle of the photo, added or taken away).
FAULTS = {
    "the left foot is missing": ("radio", (225, 788, 280, 800, False)),
    "the right foot is missing": ("radio", (590, 803, 640, 815, False)),
    "the tip of the antenna is missing": ("radio", (0, 0, 900, 254, False)),
    "a bite in the edge": ("kettle", (170, 700, 194, 722, False)),
    "the top of the knob is missing": ("kettle", (0, 0, 900, 262, False)),
    "a blob of wall beside the stem": ("lamp", (406, 700, 420, 714, True)),
    "a bite in the stem": ("lamp", (393, 700, 406, 712, False)),
}


# label: (task, change, what the check that fails is called, or nothing if the state is right)
VARIANTS: dict[str, tuple[str, Any, str]] = {
    "the house stands 0.055 m off": ("blender", lambda *a: reblend(*a, "push(0.055)"), ""),
    "the opening is only 0.2 m deep": (
        "blender",
        lambda *a: reblend(
            *a,
            "a = math.radians(TURN)\nO['Doorway'].location += Vector((math.sin(a), -math.cos(a), 0)) * 0.1".replace(
                "TURN", str(a[1]["house"]["turn"])
            ),
        ),
        "Shapes: House: the doorway's opening",
    ),
    "the tower is linked to a second collection": (
        "blender",
        lambda *a: reblend(*a, "bpy.context.scene.collection.objects.link(O['Tower'])"),
        "",
    ),
    "the tower is in another collection only": (
        "blender",
        lambda *a: reblend(
            *a,
            "bpy.data.collections['Nature'].objects.link(O['Tower'])\nbpy.data.collections['Lighthouse'].objects.unlink(O['Tower'])",
        ),
        "Order: collection Lighthouse",
    ),
    "a clear beam lies over the boat": ("blender", lambda *a: reblend(*a, "beam('glass', 0.06)"), ""),
    "a beam of light mixed with nothing lies over the boat": (
        "blender",
        lambda *a: reblend(*a, "beam('light', 0.08)"),
        "",
    ),
    "a solid cone lies over the boat": (
        "blender",
        lambda *a: reblend(*a, "beam('glass', 1.0)"),
        "Camera: nothing hides the boat",
    ),
    "thin mist lies over everything": ("blender", lambda *a: reblend(*a, "mist(0.004)"), ""),
    "mist as thick as a wall lies over everything": (
        "blender",
        lambda *a: reblend(*a, "mist(0.5)"),
        "Camera: nothing hides the boat",
    ),
    "the waves are off in the viewport": (
        "blender",
        lambda *a: reblend(*a, "O['Sea'].modifiers['Displace'].show_viewport = False"),
        "",
    ),
    "the waves are off in the render": (
        "blender",
        lambda *a: reblend(*a, "O['Sea'].modifiers['Displace'].show_render = False"),
        "Shapes: Sea: waves of the right height",
    ),
    "the jetty's planks are off in the viewport": (
        "blender",
        lambda *a: reblend(*a, "O['Plank'].modifiers['Array'].show_viewport = False"),
        "",
    ),
    "the sea is disabled in viewports": ("blender", lambda *a: reblend(*a, "O['Sea'].hide_viewport = True"), ""),
    "the sea is fine only in the render": (
        "blender",
        lambda *a: reblend(
            *a,
            "import bmesh\nb = bmesh.new()\nbmesh.ops.create_grid(b, x_segments=2, y_segments=2, size=60)\nb.to_mesh(O['Sea'].data)\n"
            "s = O['Sea'].modifiers.new('Subdivision', 'SUBSURF')\ns.subdivision_type, s.levels, s.render_levels = 'SIMPLE', 1, 7\nO['Sea'].modifiers.move(1, 0)\n"
            "O['Sea'].data.materials.clear()\nO['Sea'].data.materials.append(bpy.data.materials['Water'])",
        ),
        "",
    ),
    "an extra lies in a collection inside Extras": (
        "blender",
        lambda *a: reblend(
            *a,
            "bpy.ops.mesh.primitive_cube_add(size=.2, location=(0, -40, -5))\nextra(bpy.context.object, None, 'Birds')",
        ),
        "",
    ),
    "an extra lies outside Extras": (
        "blender",
        lambda *a: reblend(*a, "bpy.ops.mesh.primitive_cube_add(size=.2, location=(0, -40, -5))"),
        "Order: nothing else lies outside Extras",
    ),
    "the tower is open at the top": (
        "blender",
        lambda *a: reblend(
            *a,
            "import bmesh\nb = bmesh.new()\nme = O['Tower'].data\nb.from_mesh(me)\ntop = max(v.co.z for v in b.verts)\n"
            "bmesh.ops.delete(b, geom=[f for f in b.faces if all(v.co.z > top - .01 for v in f.verts)], context='FACES')\nb.to_mesh(me)",
        ),
        "Shapes: Tower: closed at the gallery floor",
    ),
    "the cap is upside down": (
        "blender",
        lambda *a: reblend(
            *a, "z = max(v.co.z for v in O['Cap'].data.vertices)\nfor v in O['Cap'].data.vertices: v.co.z = z - v.co.z"
        ),
        "Shapes: Cap: a cone, wide at the bottom and pointed at the top",
    ),
    "the ring is a disc": (
        "blender",
        lambda *a: reblend(
            *a,
            "me = O['Rail ring'].data\nR = max(math.hypot(v.co.x, v.co.y) for v in me.vertices) - .04\nfor v in me.vertices:\n"
            " if math.hypot(v.co.x, v.co.y) < R: v.co.x *= .1; v.co.y *= .1",
        ),
        "Shapes: Rail ring: a ring and not a disc",
    ),
    "the sky is black": (
        "blender",
        lambda *a: reblend(*a, "sky((0, 0, 0, 1))"),
        "Light: the sky is neither black nor grey",
    ),
    "the sky is Blender's grey": (
        "blender",
        lambda *a: reblend(*a, "sky((.05, .05, .05, 1))"),
        "Light: the sky is neither black nor grey",
    ),
    "the sky is a gradient from black to white": (
        "blender",
        lambda *a: reblend(*a, "gradient((0, 0, 0, 1), (.5, .5, .5, 1))"),
        "Light: the sky is neither black nor grey",
    ),
    "the sky is a gradient from orange to blue": (
        "blender",
        lambda *a: reblend(*a, "gradient((.6, .2, .05, 1), (.02, .03, .1, 1))"),
        "",
    ),
    "the sky is a dark blue dusk": ("blender", lambda *a: reblend(*a, "sky((.008, .012, .035, 1))"), ""),
    "the cutter has a material, and the Boolean does not carry it over": (
        "blender",
        lambda *a: reblend(*a, "cutter('INDEX')"),
        "",
    ),
    "the inside of the opening shows the cutter's material": (
        "blender",
        lambda *a: reblend(*a, "cutter('TRANSFER')"),
        "Materials: Lime wash: on House",
    ),
    "one wall of the house has a second material": (
        "blender",
        lambda *a: reblend(
            *a, "h = O['House'].data\nh.materials.append(paint('Paint'))\nh.polygons[2].material_index = 1"
        ),
        "Materials: Lime wash: on House",
    ),
    "a star is 5.0 mm wide in the field W": ("inkscape", lambda *a: resize(*a, 5.0), ""),
    "a star is 5.8 mm wide in the field W": (
        "inkscape",
        lambda *a: resize(*a, 5.8),
        "Stars: the Plough stands as in the sketch",
    ),
    "the path of a smooth hill starts in the middle of its ridge": ("inkscape", lambda *a: begin(*a), ""),
    "the path of a hill starts at a corner of its ridge": (
        "inkscape",
        lambda *a: begin(*a, 0.4),
        "Hills: Near hills: the ridge is smooth",
    ),
    "the labels were typed into frames": (
        "inkscape",
        lambda *a: redraw(*a, r'<tspan sodipodi:role="line" (x="[^"]*" y="[^"]*")>', r"<tspan \1>"),
        "",
    ),
    "a framed label has the wrong date": (
        "inkscape",
        lambda t, p, end: (
            redraw(t, p, end, r'<tspan sodipodi:role="line" (x="[^"]*" y="[^"]*")>', r"<tspan \1>"),
            redraw(t, p, end, f">{p['dates'][2]}<", f">{p['dates'][5]}<"),
        ),
        "Text: label Første kvarter: words, font, size and colour",
    ),
    "a hill lies alone in a group with its name": (
        "inkscape",
        lambda *a: redraw(
            *a, r'<path inkscape:label="Far hills"([^>]*)/>', r'<g inkscape:label="Far hills"><path\1/></g>'
        ),
        "",
    ),
    "the button lies 1 pixel to the right": ("gimp", lambda *a: repaint(*a, "L['Button']['x'] += 1"), ""),
    "the button is 1 pixel wider": ("gimp", lambda *a: repaint(*a, WIDER.replace("BY", "1")), ""),
    "the button is 3 pixels wider": (
        "gimp",
        lambda *a: repaint(*a, WIDER.replace("BY", "3")),
        "Text and button: Button: size and place",
    ),
    "the button has square corners and lies 1 pixel to the right": (
        "gimp",
        lambda *a: repaint(
            *a,
            "L['Button']['x'] += 1\nq = L['Button']['pixels']\nq[:, :, 3] = np.where(q[:, :, 3].max(0)[None, :] * q[:, :, 3].max(1)[:, None] > 0, 255, 0)\n"
            "q[:, :, :3] = np.median(q[q[:, :, 3] > 0][:, :3], 0)",
        ),
        "Text and button: Button: rounded corners",
    ),
    "font and size of the headline were set on the canvas": (
        "gimp",
        lambda t, p, end: retype(t, p, end, 40, p["headline"]["size"], "Noto Serif Display"),
        "",
    ),
    "the headline was made too large on the canvas": (
        "gimp",
        lambda t, p, end: retype(t, p, end, p["headline"]["size"], 80, "Noto Serif Display", "Noto Serif Display"),
        "Text and button: Headline: font, size and colour",
    ),
    "the headline got a wrong font on the canvas": (
        "gimp",
        lambda t, p, end: retype(t, p, end, 40, p["headline"]["size"], "Noto Sans Display"),
        "Text and button: Headline: font, size and colour",
    ),
}


class Graders(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def failed(self, t: Any, p: dict[str, Any], end: Path) -> list[str]:
        out: list[str] = []

        def check(name: str, ok: Any, detail: Any = "") -> bool:
            if not ok:
                out.append(f"{name}: {str(detail)[:200]}")
            return bool(ok)

        t.verify(p, end, check)
        return out

    def both(self, name: str, make: Any) -> None:
        t = task(name)
        for seed in SEEDS:
            p, end = t.params(seed), self.folder / str(seed)
            for path, data in make(t, p).items():
                file = home(end, path)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
            with self.subTest(seed=seed):
                self.assertEqual(self.failed(t, p, end), [])
        p, end = t.params(SEEDS[0]), self.folder / str(SEEDS[0])
        for label, damage in t.wrong(p).items():
            with self.subTest(wrong=label):
                copy = self.folder / "wrong"
                shutil.copytree(end, copy)
                damage(copy)
                self.assertNotEqual(self.failed(t, p, copy), [])
                shutil.rmtree(copy)

    def variants(self, name: str, make: Any) -> None:
        t = task(name)
        p, end = t.params(1), self.folder / "right"
        for path, data in make(t, p).items():
            file = home(end, path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        part, parts = map(int, os.environ.get("PART", "0/1").split("/"))  # several processes can share the variants
        for label, (_, change, expected) in [v for v in VARIANTS.items() if v[1][0] == name][part::parts]:
            with self.subTest(variant=label):
                copy = self.folder / "variant"
                shutil.copytree(end, copy)
                change(t, p, copy)
                # The picture was made before the change, so what compares it is left out.
                failed = [
                    f.split(": {")[0] for f in self.failed(t, p, copy) if not f.startswith(("Render:", "Export:"))
                ]
                if expected:
                    self.assertIn(expected, [f[: len(expected)] for f in failed], failed)
                else:
                    self.assertEqual(failed, [])
            shutil.rmtree(self.folder / "variant", ignore_errors=True)

    def test_a_fine_subdivision_may_round_the_edge_of_the_floor(self) -> None:
        t = task("blender")  # on this seed the rounded tower stays within the tolerance of the outline
        p, end = t.params(950), self.folder / "right"
        for path, data in blender(t, p).items():
            home(end, path).parent.mkdir(parents=True, exist_ok=True)
            home(end, path).write_bytes(data)
        reblend(t, p, end, "s = O['Tower'].modifiers.new('Subdivision', 'SUBSURF')\ns.levels = s.render_levels = 4")
        self.assertEqual([f for f in self.failed(t, p, end) if not f.startswith("Render:")], [])

    def test_size_and_cut_of_the_product_are_judged_apart(self) -> None:
        """A size 3 pixels off and a cut 2 pixels off are both allowed, also together. A cut 4 pixels off is not, at any size."""
        t = task("gimp")
        right = [(0, 0, 0), (3, 0, -2), (3, 0, 2), (-3, 0, -2), (-3, 0, 2), (0, 4, 0)]
        wrong = {
            (3, 0, -4): "Product: nothing of it is missing",
            (-3, 0, 4): "Product: nothing of the wall shows",
            (6, 0, 0): "Product: height",
            (0, 6, 0): "Product: place",
        }
        cases = [(seed, case) for seed in (950, 951, 952) for case in (*right, *wrong)]  # radio, kettle, lamp
        cases.append((43, (3, 2, 2)))  # a lamp whose size and foot can only be found together
        for seed, case in cases:
            p = t.params(seed)
            with self.subTest(seed=seed, kind=p["product"]["kind"], case=case):
                end = self.folder / "cut"
                file = home(end, t.XCF)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(cut_out(t, p, *case))
                failed = [f for f in self.failed(t, p, end) if f.startswith("Product")]
                if case in wrong:
                    self.assertTrue([f for f in failed if f.startswith(wrong[case])], failed)
                else:
                    self.assertEqual(failed, [])

    def test_a_small_fault_in_the_cut_is_found(self) -> None:
        t = task("gimp")
        for label, (kind, patch) in FAULTS.items():
            with self.subTest(label):
                p = t.params({"radio": 950, "kettle": 951, "lamp": 952}[kind])
                self.assertEqual(p["product"]["kind"], kind)
                file = home(self.folder / "cut", t.XCF)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(cut_out(t, p, patches=(patch,)))
                failed = [f.split(": {")[0] for f in self.failed(t, p, self.folder / "cut")]
                self.assertIn("Product: the cut follows the outline", failed)

    def test_the_outline_of_the_radio_ends_where_its_feet_end_in_the_photo(self) -> None:
        import numpy as np
        from PIL import Image

        photos = task("gimp").HERE / "photos"
        inside = np.asarray(Image.open(photos / "radio-alpha.png").convert("L")) > 127
        light = np.asarray(Image.open(photos / "radio.jpg").convert("L"))
        for columns in (
            range(243, 262, 3),
            range(605, 621, 3),
        ):  # the middle of each foot: black rubber, and under it the lit floor
            for x in columns:
                low = int(np.nonzero(inside[:, x])[0].max())
                with self.subTest(x=x):
                    self.assertLess(light[low - 1, x], 30)
                    self.assertGreater(light[low + 3, x], 45)

    def test_a_reader_that_is_stopped_is_not_the_file_s_fault(self) -> None:
        for script, kind in {"sleep 9": Infra, "kill -9 $$": Infra, "exit 3": RuntimeError}.items():
            with self.subTest(script), self.assertRaises(kind) as caught:
                contained(f"{script} # {os.urandom(4).hex()}", {}, 2)
            self.assertEqual(isinstance(caught.exception, Infra), kind is Infra)

    def test_variants_blender(self) -> None:
        self.variants("blender", blender)

    def test_variants_inkscape(self) -> None:
        self.variants("inkscape", inkscape)

    def test_variants_gimp(self) -> None:
        self.variants("gimp", gimp)

    def test_blender(self) -> None:
        self.both("blender", blender)

    def test_inkscape(self) -> None:
        self.both("inkscape", inkscape)

    def test_gimp(self) -> None:
        self.both("gimp", gimp)


if __name__ == "__main__":
    unittest.main()
