"""Runs in a clean Blender: makes the start scene, or a right end state to test the verifier with. Not used by a trial."""

import json
import math
import sys

import bpy
from mathutils import Euler, Vector

p = json.load(open("/in/params.json"))
what = sys.argv[-1]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.world = bpy.data.worlds.new("World")
scene.world.use_nodes = True
main = bpy.data.collections.new("Collection")
scene.collection.children.link(main)
w, h = p["sheet"]
for name, file, size, turn, place in (
    ("Drawing", "tower", max(w, h), math.radians(90), (0, 3, h / 2 - 0.7)),
    ("Plan", "plan", max(p["plan"]), 0, (0, 0, -2.2)),
):
    image = bpy.data.images.load(f"/tmp/{file}.png")
    image.pack()
    image.filepath = f"//{file}.png"
    sheet = bpy.data.objects.new(name, None)
    sheet.empty_display_type, sheet.data, sheet.empty_display_size = "IMAGE", image, size
    sheet.rotation_euler, sheet.location = (turn, 0, 0), place
    sheet.use_empty_image_alpha, sheet.color[3] = True, 0.9
    main.objects.link(sheet)
scene.unit_settings.system = "METRIC"


def material(name: str, metallic: float = 0, rough: float = 0.6, glow: float = 0) -> bpy.types.Material:
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    node = m.node_tree.nodes["Principled BSDF"]
    node.inputs["Base Color"].default_value = (*linear(p["colours"][name]), 1)
    node.inputs["Metallic"].default_value, node.inputs["Roughness"].default_value = metallic, rough
    if glow:
        node.inputs["Emission Color"].default_value = (*linear(p["colours"][name]), 1)
        node.inputs["Emission Strength"].default_value = glow
        m.shadow_method = "NONE"
    return m


def linear(text: str) -> list[float]:
    return [
        (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
        for v in (int(text[i : i + 2], 16) / 255 for i in (1, 3, 5))
    ]


def add(
    name: str,
    verts: list,
    faces: list,
    at: tuple,
    turn: float,
    mat: bpy.types.Material | None,
    where: str,
    smooth: bool = False,
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    ob = bpy.data.objects.new(name, mesh)
    ob.location, ob.rotation_euler = at, (0, 0, math.radians(turn))
    if mat:
        mesh.materials.append(mat)
    for f in mesh.polygons:
        f.use_smooth = smooth
    group(where).objects.link(ob)
    return ob


def group(name: str) -> bpy.types.Collection:
    if name not in bpy.data.collections:
        scene.collection.children.link(bpy.data.collections.new(name))
    return bpy.data.collections[name]


def box(x: float, y: float, z: float) -> tuple[list, list]:
    v = [(sx * x / 2, sy * y / 2, sz * z / 2) for sz in (-1, 1) for sy in (-1, 1) for sx in (-1, 1)]
    return v, [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]


def turned(line: list, n: int) -> tuple[list, list]:
    """A closed solid of revolution from (radius, height) points."""
    v = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z) for r, z in line for i in range(n)]
    f = [
        (k * n + i, k * n + (i + 1) % n, (k + 1) * n + (i + 1) % n, (k + 1) * n + i)
        for k in range(len(line) - 1)
        for i in range(n)
    ]
    return v, f + [tuple(range(n))[::-1], tuple(range((len(line) - 1) * n, len(line) * n))]


def reference() -> None:
    g, lantern, cap, rail = p["gallery"], p["lantern"], p["cap"], p["rail"]
    b0, b1 = p["band"]
    line = sorted({(r, z) for r, z in map(tuple, p["line"])} | {(at(b0), b0), (at(b1), b1)}, key=lambda v: (v[1], v[0]))
    tower = add("Tower", *turned(line, 48), (0, 0, 0), 0, material("Plaster"), "Lighthouse", True)
    tower.data.materials.append(material("Band"))
    for f in tower.data.polygons:
        if b0 < f.center.z < b1:
            f.material_index = 1
    add(
        "Lantern",
        *turned([(lantern["radius"], -lantern["height"] / 2), (lantern["radius"], lantern["height"] / 2)], 32),
        (0, 0, g + lantern["height"] / 2),
        0,
        material("Lamp glass", glow=6),
        "Lighthouse",
        True,
    )
    slate = material("Slate")
    add(
        "Cap",
        *turned([(cap["radius"], 0), (0.0001, cap["height"])], 32),
        (0, 0, g + lantern["height"]),
        0,
        slate,
        "Lighthouse",
    )
    iron = material("Iron", 1, 0.4)
    post = add(
        "Rail post",
        *turned([(rail["thick"], 0), (rail["thick"], rail["height"])], 12),
        (0, 0, g),
        0,
        iron,
        "Lighthouse",
    )
    for v in post.data.vertices:
        v.co.x += rail["radius"]
    turn = bpy.data.objects.new("Turn", None)
    turn.location, turn.rotation_euler = (0, 0, g), (0, 0, 2 * math.pi / rail["posts"])
    group("Lighthouse").objects.link(turn)
    m = post.modifiers.new("Array", "ARRAY")
    m.count, m.use_relative_offset, m.use_object_offset, m.offset_object = rail["posts"], False, True, turn
    ring = [
        (rail["radius"] + 0.04 * math.cos(a), 0.04 * math.sin(a)) for a in (2 * math.pi * i / 12 for i in range(13))
    ]
    v, f = turned(ring, 48)
    add("Rail ring", v, f[:-2], (0, 0, g + rail["height"]), 0, iron, "Lighthouse", True)
    rock = p["rock"]
    n = len(rock["outline"])
    ob = add(
        "Rock",
        [(*q, z) for z in (-rock["depth"], 0) for q in rock["outline"]],
        [tuple(range(n))[::-1], tuple(range(n, 2 * n)), *((i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n))],
        (0, 0, 0),
        0,
        material("Granite", rough=0.9),
        "Nature",
    )
    m = ob.modifiers.new("Bevel", "BEVEL")
    m.width, m.segments = rock["bevel"], rock["segments"]
    house, roof = p["house"], p["roof"]
    x, y, z = house["size"]
    ob = add("House", *box(x, y, z), (*house["at"], z / 2), house["turn"], material("Lime wash"), "Homestead")
    a = math.radians(house["turn"])
    dx, dy = house["at"][0] + math.sin(a) * y / 2, house["at"][1] - math.cos(a) * y / 2
    door = add(
        "Doorway", *box(house["door"][0], 0.6, house["door"][1] * 2), (dx, dy, 0), house["turn"], None, "Homestead"
    )
    door.hide_render = True
    m = ob.modifiers.new("Boolean", "BOOLEAN")
    m.operation, m.object = "DIFFERENCE", door
    x, y = x / 2 + roof["over"], y / 2 + roof["over"]
    add(
        "Roof",
        [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0), (-x, 0, roof["height"]), (x, 0, roof["height"])],
        [(0, 3, 2, 1), (0, 1, 5, 4), (2, 3, 4, 5), (0, 4, 3), (1, 2, 5)],
        (*house["at"], z),
        house["turn"],
        slate,
        "Homestead",
    )
    pier, side = p["pier"], p["side"]
    wood = material("Timber", rough=0.8)
    ob = add("Plank", *box(*pier["size"]), (-side * pier["start"][0], *pier["start"][1:]), 0, wood, "Nature")
    m = ob.modifiers.new("Array", "ARRAY")
    m.count, m.use_relative_offset, m.use_constant_offset = pier["count"], False, True
    m.constant_offset_displace = (-side * pier["step"], 0, 0)
    n, s = 220, p["sea"]["size"]
    ob = add(
        "Sea",
        [(s * (i / n - 0.5), s * (j / n - 0.5), 0) for j in range(n + 1) for i in range(n + 1)],
        [
            (j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i)
            for j in range(n)
            for i in range(n)
        ],
        (0, 0, p["sea"]["level"]),
        0,
        material("Water", rough=p["rough"]),
        "Nature",
        True,
    )
    m = ob.modifiers.new("Displace", "DISPLACE")
    m.texture = bpy.data.textures.new("Waves", "CLOUDS")
    m.texture.noise_scale, m.strength = 1.2, 0.5
    hull, mast, sail = p["hull"], p["mast"], p["sail"]
    z = hull["size"][2] / 2
    line = [*hull["deck"], *[[a, -b] for a, b in reversed(hull["deck"][:-1])]][::-1]
    n = len(line)
    v = [(a, b, z) for a, b in line] + [(a * 0.88, b * 0.6, -z) for a, b in line]
    boat = add(
        "Hull",
        v,
        [tuple(range(n)), tuple(range(n, 2 * n))[::-1], *((i, i + n, (i + 1) % n + n, (i + 1) % n) for i in range(n))],
        (*hull["at"], hull["bottom"] + z),
        hull["turn"],
        wood,
        "Boat",
    )
    v, f = turned([(mast["radius"], 0), (mast["radius"], mast["height"])], 12)
    ob = add("Mast", v, f, (0, 0, z), 0, wood, "Boat")
    ob.parent = boat
    ob = add(
        "Sail",
        [(0, 0, sail["from"]), (0, 0, sail["to"]), (-sail["foot"], 0, sail["from"])],
        [(0, 1, 2)],
        (0, 0, z),
        0,
        material("Sailcloth"),
        "Boat",
    )
    ob.parent = boat
    m = ob.modifiers.new("Solidify", "SOLIDIFY")
    m.thickness = sail["thick"]
    lamp = bpy.data.lights.new("Lamp", "SPOT")
    lamp.energy, lamp.spot_size = p["lamp"]["power"], math.radians(p["lamp"]["cone"])
    ob = bpy.data.objects.new("Lamp", lamp)
    ob.location = (0, 0, g + lantern["height"] / 2)
    ob.rotation_euler = (Vector((*hull["at"], hull["bottom"] + z)) - ob.location).to_track_quat("-Z", "Y").to_euler()
    group("Lighthouse").objects.link(ob)
    sun = bpy.data.lights.new("Evening sun", "SUN")
    sun.energy, sun.color = p["sun"]["strength"], linear(p["sun"]["colour"])
    ob = bpy.data.objects.new("Evening sun", sun)
    ob.rotation_euler = Euler((math.radians(76), 0, math.radians(p["side"] * 50)))
    scene.collection.objects.link(ob)
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (*linear("#5a4a78"), 1)
    lens = bpy.data.cameras.new("Camera")
    lens.lens = p["lens"]
    lens.clip_end = 1000
    ob = bpy.data.objects.new("Camera", lens)
    ob.location, ob.rotation_euler = p["view"][:3], [math.radians(v) for v in p["view"][3:]]
    scene.collection.objects.link(ob)
    scene.camera = ob
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x, scene.render.resolution_y = 1600, 900


def at(z: float) -> float:
    return next(
        r0 + (r1 - r0) * (z - z0) / (z1 - z0) for (r0, z0), (r1, z1) in zip(p["line"], p["line"][1:]) if z0 <= z <= z1
    )


if what == "reference":
    reference()
for screen in bpy.data.screens:  # what a person sees first: the drawing from the front
    for area in screen.areas:
        if area.type == "VIEW_3D":
            view = area.spaces[0].region_3d
            view.view_location, view.view_distance = (0, 0, 2.6), 16
            view.view_rotation = Euler((math.radians(80), 0, math.radians(15))).to_quaternion()
bpy.ops.wm.save_as_mainfile(filepath="/out/scene.blend", compress=True)
