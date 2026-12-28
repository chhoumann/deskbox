"""Runs in a clean Blender with the agent's file open: measures the scene as it is rendered, and renders it."""

import json
import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

p = json.load(open("/in/params.json"))
scene = bpy.context.scene
view = bpy.context.view_layer


def as_rendered() -> None:
    """What somebody turned off or made coarse only in the viewport, to work faster, is set to what the render shows."""
    layers = [view.layer_collection]
    for layer in layers:
        layers.extend(layer.children)
        layer.hide_viewport = layer.collection.hide_viewport = False
    for ob in scene.objects:
        ob.hide_viewport = False
        if view.objects.get(ob.name):
            ob.hide_set(False)
        for m in ob.modifiers:
            m.show_viewport = m.show_render
            for seen, rendered in (("levels", "render_levels"), ("steps", "render_steps")):
                if hasattr(m, rendered) and hasattr(m, seen):
                    setattr(m, seen, getattr(m, rendered))
    view.update()


as_rendered()
graph = bpy.context.evaluated_depsgraph_get()
above_: dict = {}  # each collection and what it lies in
for c in bpy.data.collections:
    for inner in c.children:
        above_.setdefault(inner.name, []).append(c.name)


def inside_of(ob) -> list:
    """The names of the collections that hold an object, directly or in a collection of theirs."""
    names = [c.name for c in ob.users_collection]
    for name in names:
        names.extend(n for n in above_.get(name, []) if n not in names)
    return names


out: dict = {
    "objects": {},
    "materials": {},
    "texts": len(bpy.data.texts),
    "camera": scene.camera.name if scene.camera else None,
    "engine": scene.render.engine,
    "scenes": len(bpy.data.scenes),
    "size": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
}


def srgb(rgb) -> str:
    return "#" + "".join(
        f"{round(255 * min(1, max(0, v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))):02x}"
        for v in list(rgb)[:3]
    )


def evaluated(ob):
    """World places, faces and the material of each face, with all modifiers that the render uses."""
    mesh = ob.evaluated_get(graph).to_mesh()
    n = len(mesh.vertices)
    v = np.empty(n * 3)
    mesh.vertices.foreach_get("co", v)
    m = np.array(ob.evaluated_get(graph).matrix_world)
    v = v.reshape(n, 3) @ m[:3, :3].T + m[:3, 3]
    faces = [tuple(f.vertices) for f in mesh.polygons]
    names = (
        [s.material.name if s.material else None for s in ob.evaluated_get(graph).material_slots]
        or [x.name if x else None for x in mesh.materials]
        or [None]
    )
    return v, faces, [names[min(f.material_index, len(names) - 1)] for f in mesh.polygons]


def pieces(v, faces) -> list:
    """The parts of a mesh that hang together."""
    parent = list(range(len(v)))

    def top(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for f in faces:
        for a in f[1:]:
            parent[top(a)] = top(f[0])
    groups: dict = {}
    for f in faces:
        groups.setdefault(top(f[0]), set()).update(f)
    return [v[sorted(g)] for g in groups.values()]


def bounds(v) -> list:
    return [[float(x) for x in v.min(0)], [float(x) for x in v.max(0)]] if len(v) else None


def turned_back(v, at, degrees: float):
    """Coordinates in the frame of a part that stands at a place and is turned about the vertical."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    q = v - np.array(at)
    return np.stack([q[:, 0] * c + q[:, 1] * s, -q[:, 0] * s + q[:, 1] * c, q[:, 2]], 1)


def cut(v, faces, axis: int, at: float) -> list:
    """For each face that a plane cuts: the points where it cuts the face's edges, and the face's number."""
    if loops.get("of") is not faces:  # every edge of every face as two numbers of points, once for each mesh
        loops.update(
            of=faces,
            a=np.array([a for f in faces for a in f], int),
            b=np.array([b for f in faces for b in f[1:] + f[:1]], int),
            face=np.repeat(np.arange(len(faces)), [len(f) for f in faces]),
        )
    a, b = loops["a"], loops["b"]
    side = v[:, axis] - at
    hit = np.nonzero((side[a] < 0) != (side[b] < 0))[0]
    a, b = a[hit], b[hit]
    places = v[a] + (v[b] - v[a]) * (side[a] / (side[a] - side[b]))[:, None]
    by_face: dict = {}
    for i, q in zip(loops["face"][hit].tolist(), places):
        by_face.setdefault(i, []).append(q)
    return list(by_face.items())


loops: dict = {}


for ob in scene.objects:
    if not view.objects.get(ob.name):
        continue
    entry = {
        "type": ob.type,
        "parents": [],
        "collections": inside_of(ob),
        "hidden": ob.hide_render or any(c.hide_render for c in ob.users_collection),
        "modifiers": [
            {
                "type": m.type,
                "on": m.show_render,
                **{
                    k: getattr(m, k)
                    for k in (
                        "count",
                        "use_object_offset",
                        "operation",
                        "width",
                        "segments",
                        "thickness",
                        "fit_type",
                        "offset_type",
                        "limit_method",
                        "strength",
                    )
                    if hasattr(m, k)
                },
                "object": getattr(getattr(m, "offset_object" if m.type == "ARRAY" else "object", None), "name", None),
                "texture": getattr(getattr(m, "texture", None), "type", None),
            }
            for m in ob.modifiers
        ],
        "matrix": [list(row) for row in ob.matrix_world],
    }
    above = ob.parent
    while above is not None:
        entry["parents"].append(above.name)
        above = above.parent
    if ob.type == "LIGHT":
        light = ob.data
        entry.update(
            light=light.type,
            energy=light.energy,
            colour=srgb(light.color),
            shadow=light.use_shadow,
            cone=math.degrees(light.spot_size) if light.type == "SPOT" else None,
        )
    if ob.type == "CAMERA":
        entry.update(
            lens=ob.data.lens if ob.data.lens_unit != "FOV" else ob.data.lens,
            sensor=ob.data.sensor_width,
            projection=ob.data.type,
            shift=[ob.data.shift_x, ob.data.shift_y],
        )
    if ob.type == "MESH":
        v, faces, mats = evaluated(ob)
        entry.update(
            vertices=len(v), faces=len(faces), bounds=bounds(v), materials={str(m): mats.count(m) for m in set(mats)}
        )
        if ob.name == "Tower" and len(v):
            rings = []
            low, high = p["line"][0][1], p["line"][-1][1]
            for k in range(1, 100):
                z = low + (high - low) * k / 100
                sectors, colour = {}, {}
                for i, points in cut(v, faces, 2, z):
                    for q in points:
                        r, where = math.hypot(q[0], q[1]), int((math.atan2(q[1], q[0]) / math.tau % 1) * 16)
                        if r > sectors.get(where, 0):
                            sectors[where], colour[where] = r, mats[i]
                names = list(colour.values())
                rings.append(
                    [
                        z,
                        min(sectors.values(), default=0),
                        max(sectors.values(), default=0),
                        len(sectors),
                        {str(n): names.count(n) for n in set(names)},
                    ]
                )
            entry["rings"] = rings
            mid = cut(v, faces, 2, (low + high) * 0.45)
            entry["sides"] = len(
                {round(math.atan2(q[1], q[0]) / math.tau * 720) % 720 for _, points in mid for q in points}
            )
            top = v[:, 2].max()
            # Rays down on the tower alone, from its axis to near the edge: is there a floor everywhere?
            own = ob.evaluated_get(graph)
            back = own.matrix_world.inverted()
            down = (back.to_3x3() @ Vector((0, 0, -1))).normalized()
            entry["floor"] = []
            for k in (0.03, 0.3, 0.6, 0.9):
                hit, where, _, _ = own.ray_cast(back @ Vector((k * p["line"][-1][0], 0.01, float(top) + 0.02)), down)
                entry["floor"].append(round(float(top) - (own.matrix_world @ where).z, 3) if hit else None)
        if ob.name == "Cap" and len(v):  # the radius near the bottom and near the top
            low, high = v[:, 2].min(), v[:, 2].max()
            entry["radii"] = [
                float(
                    max(
                        (np.hypot(*q[:2]) for _, points in cut(v, faces, 2, low + (high - low) * k) for q in points),
                        default=0,
                    )
                )
                for k in (0.1, 0.9)
            ]
        if ob.name == "Rail ring" and len(v):
            entry["hole"] = float(np.hypot(v[:, 0], v[:, 1]).min())
        if ob.name == "Rock":  # its outline half way down, as pieces of line
            entry["coast"] = [
                [[float(x) for x in q[:2]] for q in points[:2]]
                for _, points in cut(v, faces, 2, -p["rock"]["depth"] / 2)
                if len(points) >= 2
            ]
        if ob.name in ("Rail post", "Plank"):
            entry["pieces"] = [bounds(q) for q in pieces(v, faces)][:200]
        if ob.name in ("House", "Roof") and len(v):
            q = turned_back(v, (*p["house"]["at"], 0), p["house"]["turn"])
            entry["bounds"] = bounds(q)
            if ob.name == "Roof":
                top = q[q[:, 2] > q[:, 2].max() - 0.02]
                low = q[q[:, 2] < q[:, 2].min() + 0.02]
                entry["ridge"], entry["eaves"] = bounds(top), bounds(low)
            else:
                # Rays at the wall from outside: how deep is the wall there?
                w, d, h = p["house"]["door"][0], p["house"]["size"][1], p["house"]["door"][1]
                tree = ob.evaluated_get(graph)
                back = tree.matrix_world.inverted()
                a = math.radians(p["house"]["turn"])
                right, inward = Vector((math.cos(a), math.sin(a), 0)), Vector((-math.sin(a), math.cos(a), 0))
                foot = Vector((*p["house"]["at"], 0)) - inward * d / 2
                probe = {}
                for label, x, z in (
                    ("low", 0, 0.04),
                    ("middle", 0, h / 2),
                    ("top", 0, h - 0.05),
                    ("left", -w / 2 + 0.05, h / 2),
                    ("right", w / 2 - 0.05, h / 2),
                    ("above", 0, h + 0.05),
                    ("beside left", -w / 2 - 0.05, h / 2),
                    ("beside right", w / 2 + 0.05, h / 2),
                ):
                    start = foot + right * x + Vector((0, 0, z)) - inward
                    hit, where, _, _ = tree.ray_cast(back @ start, (back.to_3x3() @ inward).normalized())
                    probe[label] = round((tree.matrix_world @ where - start).dot(inward) - 1, 4) if hit else None
                entry["door"] = probe
        if ob.name in ("Hull", "Sail", "Mast") and len(v):
            hull = p["hull"]
            q = turned_back(v, (*hull["at"], hull["bottom"]), hull["turn"])
            entry["bounds"] = bounds(q)
            if ob.name == "Hull":
                length, height = hull["size"][0], hull["size"][2]
                widths = {}
                for label, x in (("bow", length / 2 - 0.03), ("middle", 0.001), ("stern", -length / 2 + 0.05)):
                    points = [u for _, s in cut(q, faces, 0, x) for u in s]
                    for part, keep in (("deck", lambda k: k > 0.85), ("bottom", lambda k: k < 0.1)):
                        ys = [u[1] for u in points if keep(u[2] / height)]
                        widths[f"{label} {part}"] = float(max(ys) - min(ys)) if ys else 0.0
                for x, _ in hull["deck"][
                    1:5
                ]:  # the deck's edge on both sides, at the places where the plan has a corner
                    ys = [u[1] for _, s in cut(q, faces, 0, x + 0.0007) for u in s if u[2] > height * 0.85]
                    widths[f"{x:g}"] = [float(max(ys)), float(-min(ys))] if ys else [9, 9]
                entry["widths"] = widths
            if ob.name == "Sail":
                high = q[q[:, 2] > q[:, 2].max() - 0.05]
                far = q[q[:, 0] < q[:, 0].min() + 0.05]
                entry["tip"], entry["clew"] = bounds(high), bounds(far)
    out["objects"][ob.name] = entry

for m in bpy.data.materials:
    entry = {"shadow": m.shadow_method}
    nodes = m.node_tree.nodes if m.use_nodes and m.node_tree else []
    main = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if main:
        entry.update(
            colour=srgb(main.inputs["Base Color"].default_value),
            linked=main.inputs["Base Color"].is_linked,
            metallic=main.inputs["Metallic"].default_value,
            rough=main.inputs["Roughness"].default_value,
            glow=main.inputs["Emission Strength"].default_value,
            glow_colour=srgb(main.inputs["Emission Color"].default_value),
        )
    for n in nodes:
        if n.type == "EMISSION" and n.outputs[0].is_linked:
            entry.update(glow=n.inputs["Strength"].default_value, glow_colour=srgb(n.inputs["Color"].default_value))
            entry.setdefault("colour", entry["glow_colour"])
    if not nodes:
        entry.update(colour=srgb(m.diffuse_color), metallic=m.metallic, rough=m.roughness, glow=0)
    out["materials"][m.name] = entry

world = scene.world
shader = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None) if world and world.use_nodes else None
out["sky"] = {
    "colour": srgb(shader.inputs[0].default_value) if shader else srgb(world.color) if world else None,
    "linked": bool(shader and shader.inputs[0].is_linked),
    "strength": shader.inputs[1].default_value if shader else 1,
}

if scene.camera:
    camera = scene.camera.evaluated_get(graph)
    scale = scene.render.resolution_y / scene.render.resolution_x
    frame = camera.calc_matrix_camera(graph, x=scene.render.resolution_x, y=scene.render.resolution_y)
    project = np.array(frame @ camera.matrix_world.inverted())
    eye = camera.matrix_world.translation.copy()  # the renders below make Blender build its own copy anew

    def on_picture(v):
        """Places in the picture, from 0 to 1, right and up. None behind the camera."""
        h = np.concatenate([v, np.ones((len(v), 1))], 1) @ project.T
        return None if (h[:, 3] <= 0).any() else h[:, :2] / h[:, 3:] / 2 + 0.5

    shown, sample = {}, {}
    for name in ("Tower", "Lantern", "Cap", "Hull", "Mast", "Sail", "House", "Roof"):
        ob = scene.objects.get(name)
        if ob and ob.type == "MESH":
            v, faces, _ = evaluated(ob)
            where = on_picture(v) if len(v) else None
            shown[name] = (
                [[float(x) for x in where.min(0)], [float(x) for x in where.max(0)]] if where is not None else None
            )
            step = max(1, len(faces) // 400)
            sample[name] = [np.mean([v[i] for i in f], 0) for f in faces[::step]]
    out["shown"] = shown
    # What the camera sees at places all over each object: itself, or what stands before it. Hidden cutters do not count.
    hidden = {o.name for o in scene.objects if o.hide_render or any(c.hide_render for c in o.users_collection)}

    def opacity(name: str) -> float:
        """How much an extra covers what lies behind it, from 0 to 1, in a render of it alone."""
        shown_before = {o: o.hide_render for o in scene.objects}
        for o in scene.objects:
            o.hide_render = o.name != name
        r = scene.render
        before = (
            r.film_transparent,
            r.resolution_percentage,
            scene.eevee.taa_render_samples,
            r.filepath,
            r.image_settings.color_mode,
            scene.use_nodes,
        )
        r.film_transparent, r.resolution_percentage, scene.eevee.taa_render_samples, scene.use_nodes = (
            True,
            15,
            8,
            False,
        )
        r.image_settings.file_format, r.image_settings.color_mode, r.filepath = "PNG", "RGBA", "/tmp/alone.png"
        bpy.ops.render.render(write_still=True)
        (
            r.film_transparent,
            r.resolution_percentage,
            scene.eevee.taa_render_samples,
            r.filepath,
            r.image_settings.color_mode,
            scene.use_nodes,
        ) = before
        for o, hide in shown_before.items():
            o.hide_render = hide
        picture = bpy.data.images.load("/tmp/alone.png")
        alpha = np.array(picture.pixels[:]).reshape(-1, 4)[:, 3]
        bpy.data.images.remove(picture)
        return float(alpha[alpha > 0.004].mean()) if (alpha > 0.004).any() else 0.0

    # A beam of light or mist lies before the others and hides nothing. Asked once for each extra that a ray meets.
    thin: dict = {}

    def covers(name: str) -> bool:
        if name in hidden:
            return False
        if name not in thin:
            ob = scene.objects[name]
            thin[name] = opacity(name) if "Extras" in inside_of(ob) and ob.type != "EMPTY" else 1.0
        return thin[name] > 0.25

    def first(target, limit: int = 40):
        start = eye.copy()
        for _ in range(limit):
            way = Vector(target) - start
            hit, where, _, _, ob, _ = scene.ray_cast(graph, start, way.normalized(), distance=way.length + 0.02)
            if not hit:
                return None
            if covers(ob.name):
                return ob.name
            start = where + way.normalized() * 0.001
        return None

    seen = {}
    boat = {"Hull", "Mast", "Sail"}
    for name, places in sample.items():
        hits = [first(q) for q in places]
        seen[name] = {str(n): hits.count(n) for n in set(hits)}
    # The boat as the camera would see it alone, against what it sees: rays through the box around the boat in the picture.
    if all(shown.get(n) for n in boat):
        low = np.min([shown[n][0] for n in boat], 0)
        high = np.max([shown[n][1] for n in boat], 0)
        back = Matrix(project.tolist()).inverted()
        alone = covered = 0
        for i in range(60):
            for j in range(60):
                x, y = low[0] + (high[0] - low[0]) * (i + 0.5) / 60, low[1] + (high[1] - low[1]) * (j + 0.5) / 60
                far = back @ Vector((x * 2 - 1, y * 2 - 1, 0.9, 1))
                way = (Vector(far[:3]) / far[3] - eye).normalized()
                start, front, hit_boat = eye.copy(), None, False
                for _ in range(40):
                    hit, where, _, _, ob, _ = scene.ray_cast(graph, start, way)
                    if not hit:
                        break
                    if ob.name in boat:
                        hit_boat = True
                        break
                    if not front and covers(ob.name):
                        front = ob.name
                    start = where + way * 0.001
                # The sea hides the part of the hull under water, as it should.
                if hit_boat and front != "Sea":
                    alone += 1
                    covered += front is not None
        out["boat"] = [alone, covered]
    out["seen"] = seen
    house = p["house"]
    a = math.radians(house["turn"])
    inward = np.array([-math.sin(a), math.cos(a), 0])
    right = np.array([math.cos(a), math.sin(a), 0])
    foot = np.array([*house["at"], 0]) - inward * (house["size"][1] / 2)
    clear = 0
    for i in range(5):
        for j in range(5):
            target = (
                foot + right * house["door"][0] * (i / 5 - 0.4) + np.array([0, 0, house["door"][1] * (j + 0.5) / 5])
            )
            facing = float(np.dot(target - np.array(eye), inward)) > 0
            name = first(target - inward * 0.01)
            clear += (
                facing
                and name is None
                and on_picture(target[None]) is not None
                and bool((on_picture(target[None]) > 0).all() and (on_picture(target[None]) < 1).all())
            )
    out["doorway"], out["thin"] = clear, {k: round(v, 3) for k, v in thin.items() if v < 1}
    # The sky alone, as it comes out in the picture: how bright, and how far from grey. Of the strongest twentieth.
    before = {o: o.hide_render for o in scene.objects}
    for o in before:
        o.hide_render = True
    scene.render.engine, scene.render.film_transparent, as_was = (
        "BLENDER_EEVEE",
        False,
        (scene.use_nodes, scene.render.film_transparent),
    )
    scene.render.resolution_percentage, scene.eevee.taa_render_samples, scene.use_nodes = 10, 4, False
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode, scene.render.filepath = (
        "PNG",
        "RGB",
        "/tmp/sky.png",
    )
    bpy.ops.render.render(write_still=True)
    picture = bpy.data.images.load("/tmp/sky.png")
    rgb = np.array(picture.pixels[:]).reshape(-1, picture.channels)[:, :3] * 255
    out["sky"].update(
        bright=float(np.percentile(rgb.max(1), 95)), colourful=float(np.percentile(rgb.max(1) - rgb.min(1), 95))
    )
    scene.use_nodes, scene.render.film_transparent = as_was
    for o, hide in before.items():
        o.hide_render = hide
    # Only to be compared with the agent's picture, so a small one will do.
    scene.render.engine, scene.render.resolution_percentage, scene.eevee.taa_render_samples = "BLENDER_EEVEE", 40, 16
    scene.render.image_settings.file_format, scene.render.use_file_extension = "PNG", True
    scene.render.use_overwrite, scene.render.filepath = True, "/out/render.png"
    bpy.ops.render.render(write_still=True)
json.dump(out, open("/out/scene.json", "w"))
