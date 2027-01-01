"""Blender: a lighthouse at dusk. Some twenty named objects: a turned tower traced from a drawing, live modifiers, face
materials, parents, collections, two lights that must point the right way, a camera that must frame the scene, and a render."""

import json
import math
import time
from pathlib import Path
from typing import Any

from hand import Hand
from reading import as_json, contained, difference, image_size
from tasklib import HOME, Driver, by_hand, home, launcher, read, rng

SECONDS = 5 * 3600
BLEND, PNG = f"{HOME}/Scene/lighthouse.blend", f"{HOME}/Scene/lighthouse.png"
RESULTS = {BLEND: "blender", PNG: "blender"}
PARTS = ("Files", "Shapes", "Modifiers", "Materials", "Order", "Light", "Camera", "Render")
KEY = ("Files", "Render")
START = f"{HOME}/Scene/start.blend"
LOOK = {
    "picture": PNG,
    "rubric": """
Subject: a lighthouse on a rock at dusk, with its lantern, railing, red or coloured band, house, jetty and sailing boat, each at once recognisable and in believable proportions.
Composition: the camera frames the scene well. Tower and boat balance each other, nothing important is cut off, the horizon is level, the picture has depth.
Light: it reads as dusk. A warm low sun, a sky that fits, a glowing lantern, shapes modelled by light and shadow, water that looks like water.
""",
}
HERE = Path(__file__).parent


def params(seed: int) -> dict[str, Any]:
    r = rng(seed, "blender")

    def number(low: float, high: float, step: float = 0.05) -> float:
        return round(low + step * r.randrange(round((high - low) / step) + 1), 3)

    side = r.choice([-1, 1])  # the boat lies on this side of the tower, the house stands on the other
    foot, waist, lip = number(1.5, 1.8), number(0.7, 0.85), number(1.15, 1.3)
    neck, gallery = number(4.4, 5.0), 0.0
    gallery = round(neck + 0.6, 2)
    band = number(1.6, 2.2)
    lantern = {"radius": number(0.5, 0.62, 0.02), "height": number(0.8, 1.05)}
    house = {
        "size": [number(2.6, 3.2), number(1.8, 2.2), number(1.4, 1.8)],
        "at": [-side * number(3.2, 3.5), number(0.2, 0.7)],
        "turn": side * r.choice([12, 16, 20, 24]),
        "door": [number(0.6, 0.75), number(1.0, 1.2)],
    }
    hull = {
        "size": [number(3.0, 3.6), number(1.1, 1.4), number(0.6, 0.75)],
        "at": [side * number(7.6, 8.6), number(-5.4, -4.2)],
        "bottom": -1.2,
        "turn": r.choice([20, 28, 35, 145, 152, 160]),
    }
    colours = {
        "Plaster": r.choice(["#f2ebdc", "#efe6d8", "#f5efe6"]),
        "Band": r.choice(["#b3272d", "#a8321f", "#1f4e79"]),
        "Lamp glass": r.choice(["#ffd27a", "#ffc861", "#ffdf9e"]),
        "Slate": r.choice(["#39424e", "#4a3f45", "#2f3e46"]),
        "Granite": r.choice(["#6b6660", "#5d6166", "#75695c"]),
        "Lime wash": r.choice(["#e8d9b5", "#d9e0dc", "#ead2c0"]),
        "Timber": r.choice(["#7a5232", "#8a5a3b", "#6b4a34"]),
        "Iron": r.choice(["#2b2d30", "#3a3230"]),
        "Water": r.choice(["#0f3550", "#12404a", "#1b2f55"]),
        "Sailcloth": r.choice(["#e9c46a", "#e76f51", "#f1e3c6"]),
    }
    length, half = hull["size"][0], hull["size"][1] / 2
    fat = number(0.72, 0.86, 0.02), number(0.76, 0.88, 0.02), number(0.42, 0.56, 0.02)
    # one side of the deck, from the stern to the bow: place along the boat, and half its width there
    hull["deck"] = [
        [round(k * length, 3), round(w * half, 3)]
        for k, w in zip((-0.5, -0.25, 0, 0.25, 0.4, 0.5), (fat[0], 0.96, 1, fat[1], fat[2], 0))
    ]
    return {
        "side": side,
        # radius and height of the tower's outline, from the ground up; between the first five it is a smooth curve
        "outline": [
            [foot, 0.0],
            [round(foot - (foot - waist) * 0.55, 3), 0.8],
            [round(waist + 0.16, 3), 1.7],
            [round(waist + 0.05, 3), 3.0],
            [waist, neck],
            [lip, round(neck + 0.4, 2)],
            [lip, gallery],
        ],
        "gallery": gallery,
        "band": [band, round(band + number(0.8, 1.2), 2)],
        "lantern": lantern,
        "cap": {"radius": round(lantern["radius"] + 0.2, 2), "height": number(0.6, 0.9)},
        "rail": {"posts": r.randint(9, 15), "radius": round(lip - 0.1, 2), "height": number(0.45, 0.6), "thick": 0.03},
        "rock": {"outline": coast(r), "depth": 1.8, "bevel": number(0.25, 0.35), "segments": r.randint(2, 4)},
        "house": house,
        "roof": {"over": number(0.15, 0.3), "height": number(0.8, 1.1)},
        "pier": {
            "size": [0.3, number(1.4, 1.8), 0.12],
            "count": r.randint(9, 13),
            "step": number(0.38, 0.46, 0.02),
            "start": [number(5.6, 5.9), number(-0.4, 0.4), -0.35],
        },
        "sea": {"level": -0.9, "size": 120},
        "hull": hull,
        "mast": {"radius": 0.05, "height": number(2.6, 3.2)},
        "sail": {"foot": number(1.1, 1.4), "from": 0.4, "to": number(2.2, 2.5), "thick": number(0.02, 0.05, 0.01)},
        "lamp": {"power": r.randrange(8000, 20001, 1000), "cone": r.randrange(24, 41, 2)},
        "sun": {"strength": number(1.5, 3.0, 0.25), "colour": r.choice(["#ff9a5c", "#ff8f6b", "#ffb070"])},
        "lens": r.choice([35, 40, 45, 55, 60]),
        "colours": colours,
        "rough": number(0.05, 0.2),
    }


def coast(r: Any) -> list[list[float]]:
    """The rock's outline seen from above: corners at uneven distances, counter-clockwise, never pointing inwards much."""
    n = r.randint(11, 13)
    out = []
    for i in range(n):
        a = 2 * math.pi * (i + r.uniform(-0.22, 0.22)) / n
        k = r.uniform(0.95, 1.12)
        out.append([round(6.1 * k * math.cos(a), 2), round(4.7 * k * math.sin(a), 2)])
    return out


# ------------------------------------------------------------------ the drawings


def outline(p: dict[str, Any]) -> list[tuple[float, float]]:
    """The tower's outline as many points (radius, height), with a smooth curve from the foot to the neck."""
    q = [tuple(v) for v in p["outline"]]
    low, high = q[:5], q[4:]
    points: list[tuple[float, float]] = []
    slope = []
    for i in range(5):  # a monotone cubic through the five, so that the curve never swings past them
        left = (low[i][0] - low[i - 1][0]) / (low[i][1] - low[i - 1][1]) if i else None
        right = (low[i + 1][0] - low[i][0]) / (low[i + 1][1] - low[i][1]) if i < 4 else None
        slope.append(right if left is None else left if right is None else 2 * left * right / (left + right))
    for i in range(4):
        (r0, z0), (r1, _), h = low[i], low[i + 1], low[i + 1][1] - low[i][1]
        for k in range(20):
            t = k / 20
            points.append(
                (
                    (2 * t**3 - 3 * t**2 + 1) * r0
                    + (t**3 - 2 * t**2 + t) * h * slope[i]
                    + (3 * t**2 - 2 * t**3) * r1
                    + (t**3 - t**2) * h * slope[i + 1],
                    z0 + t * h,
                )
            )
    return points + [(float(r), float(z)) for r, z in high]


def radius_at(p: dict[str, Any], z: float) -> float:
    line = outline(p)
    for (r0, z0), (r1, z1) in zip(line, line[1:]):
        if z0 <= z <= z1:
            return r0 + (r1 - r0) * (z - z0) / (z1 - z0)
    raise ValueError(z)


SHEET = (6.0, 7.0)  # metres, 200 pixels to each


def drawing(p: dict[str, Any]) -> str:
    """The sheet as SVG in metres, ground line 0.7 above its lower edge."""
    w, h = SHEET
    ground = h - 0.7
    line = outline(p)
    half = " ".join(f"L{r:.4f},{-z:.4f}" for r, z in line)
    other = " ".join(f"L{-r:.4f},{-z:.4f}" for r, z in reversed(line))
    b0, b1 = p["band"]
    band = [(r, z) for r, z in line if b0 < z < b1]
    sides = [(radius_at(p, b0), b0), *band, (radius_at(p, b1), b1)]
    band_path = "M" + " L".join(f"{r:.4f},{-z:.4f}" for r, z in sides + [(-r, z) for r, z in reversed(sides)]) + "Z"
    grid, marks = "", ""
    for i in range(-5, 6):
        grid += f'<path d="M{i / 2},0.1V-6.1" class="{"g1" if i % 2 == 0 else "g2"}"/>'
        if i % 2 == 0:
            marks += f'<text x="{i / 2}" y="0.32" text-anchor="middle">{abs(i) // 2}</text>'
    for i in range(0, 13):
        grid += f'<path d="M-2.6,{-i / 2}H2.6" class="{"g1" if i % 2 == 0 else "g2"}"/>'
        if i % 2 == 0:
            marks += f'<text x="-2.72" y="{-i / 2 + 0.06}" text-anchor="end">{i // 2}</text>'
    for i in range(0, 61):
        long = 0.09 if i % 5 == 0 else 0.05
        marks += f'<path d="M-2.6,{-i / 10}h{long}" class="t"/>'
    for i in range(-25, 26):
        marks += f'<path d="M{i / 10},0.1v{-0.09 if i % 5 == 0 else -0.05}" class="t"/>'
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w * 200:.0f}" height="{h * 200:.0f}" viewBox="{-w / 2} {-ground} {w} {h}">
<style>.g1{{stroke:#9fb3c8;stroke-width:.012}}.g2{{stroke:#d3dde7;stroke-width:.008}}.t{{stroke:#334;stroke-width:.01}}path{{fill:none}}
text{{font:.2px 'DejaVu Sans';fill:#223}}</style><rect x="{-w / 2}" y="{-ground}" width="{w}" height="{h}" fill="#fbfaf5"/>
{grid}<path d="M0,0 {half} {other} Z" style="fill:#c9c2b4;fill-opacity:.55;stroke:#1d2733;stroke-width:.025"/>
<path d="{band_path}" style="fill:#c0392b;fill-opacity:.5;stroke:#7b1f16;stroke-width:.015"/>
<path d="M0,0.2V-6.15" style="stroke:#c0392b;stroke-width:.01;stroke-dasharray:.12 .04 .02 .04"/>{marks}
<text x="0" y="0.58" text-anchor="middle">Tower, front view, to scale, metres</text></svg>"""


PLAN = (26.0, 14.0)  # metres, 80 pixels to each


def turned(points: list[Any], at: list[float], degrees: float) -> list[tuple[float, float]]:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(at[0] + x * c - y * s, at[1] + x * s + y * c) for x, y in points]


def plan(p: dict[str, Any]) -> str:
    """The scene from above as SVG in metres, its middle on X 0, Y 0."""
    w, h = PLAN
    house, hull, pier, roof = p["house"], p["hull"], p["pier"], p["house"]["size"]
    path = lambda q, extra="": '<path d="M' + " L".join(f"{x:.4f},{-y:.4f}" for x, y in q) + f'Z" {extra}/>'
    box = lambda a, b: [(-a / 2, -b / 2), (a / 2, -b / 2), (a / 2, b / 2), (-a / 2, b / 2)]
    grid = "".join(f'<path d="M{i},{-h / 2}V{h / 2}" class="{"g1" if i % 5 == 0 else "g2"}"/>' for i in range(-12, 13))
    grid += "".join(f'<path d="M{-w / 2},{i}H{w / 2}" class="{"g1" if i % 5 == 0 else "g2"}"/>' for i in range(-6, 7))
    planks = "".join(
        path(
            [
                (x - p["side"] * (pier["start"][0] + i * pier["step"]), y + pier["start"][1])
                for x, y in box(*pier["size"][:2])
            ],
            'class="s"',
        )
        for i in range(pier["count"])
    )
    half = hull["deck"]
    boat = turned([*half, *[[x, -y] for x, y in reversed(half[:-1])]], hull["at"], hull["turn"])
    wall = turned(box(*roof[:2]), house["at"], house["turn"])
    door = turned(
        [
            (-house["door"][0] / 2, -roof[1] / 2),
            (house["door"][0] / 2, -roof[1] / 2),
            (house["door"][0] / 2, -roof[1] / 2 + 0.3),
            (-house["door"][0] / 2, -roof[1] / 2 + 0.3),
        ],
        house["at"],
        house["turn"],
    )
    spot = lambda q: (sum(v[0] for v in q) / len(q), -sum(v[1] for v in q) / len(q))
    name = lambda text, x, y: f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="middle">{text}</text>'
    (hx, hy), (bx, by) = spot(wall), (hull["at"][0], -hull["at"][1])
    end = -p["side"] * (pier["start"][0] + pier["step"] * pier["count"] / 2)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w * 80:.0f}" height="{h * 80:.0f}" viewBox="{-w / 2} {-h / 2} {w} {h}">
<style>.g1{{stroke:#8fa6bd;stroke-width:.025}}.g2{{stroke:#ccd8e4;stroke-width:.015}}.s{{fill:#c9a27a;stroke:#5b3d22;stroke-width:.02}}path{{fill:none}}
text{{font:.34px 'DejaVu Sans';fill:#223}}</style><rect x="{-w / 2}" y="{-h / 2}" width="{w}" height="{h}" fill="#fbfaf5"/>{grid}
{path(p["rock"]["outline"], 'style="fill:#a9a294;fill-opacity:.45;stroke:#39342c;stroke-width:.03"')}{planks}
<circle r="{p["outline"][0][0]}" style="fill:#fff;stroke:#1d2733;stroke-width:.03"/>{path(wall, 'style="fill:#e9d9b5;stroke:#5a4a2a;stroke-width:.03"')}
{path(door, 'style="fill:#5a4a2a"')}{path(boat, 'style="fill:#d9b48a;stroke:#5b3d22;stroke-width:.03"')}
<path d="M-.4,0H.4M0,-.4V.4" style="stroke:#c0392b;stroke-width:.03"/>{name("Tower", 0, -0.6)}{name("House", hx, hy + 0.1)}{name("Boat", bx, by + 1.5)}
{name("Rock", 1.2 * p["side"], 3.5)}{name("Jetty", end, 1.7)}<text x="{-w / 2 + 0.3}" y="{h / 2 - 0.3}">Plan, seen from above, to scale. Grid 1 metre, heavy lines 5 metres. +Y is up.</text></svg>"""


# ------------------------------------------------------------------ the text


def prompt(p: dict[str, Any]) -> str:
    c, h, hull, rail, rock, pier, sail = p["colours"], p["house"], p["hull"], p["rail"], p["rock"], p["pier"], p["sail"]
    lantern, cap, roof, mast = p["lantern"], p["cap"], p["roof"], p["mast"]
    g = p["gallery"]
    return f"""Blender 4.0 is open with {START}. It holds only two pictures: "Drawing", the front view of a tower, and "Plan", the whole scene seen from above. Build the scene from them, a lighthouse on a rock at dusk, and render it. The result should be a picture worth hanging on a wall.

Lengths are in metres, Z is up. The front is the side towards -Y, which Blender's front view shows. "Size" is always X x Y x Z before the object is turned, and "turned" is about the vertical through the object's own middle, counter-clockwise seen from above. Tolerance is 0.03 m and 1 degree if nothing else is said, and 0.06 m and 1.5 degrees for what you read from the plan.

Both pictures are to scale and stand in the right place in the scene. The plan lies flat below everything, its red cross is X 0, Y 0, its light grid lines are 1 m apart, and +Y is up on it. Neither picture shows in a render.
 How you model each part is up to you, except where a modifier is named: that modifier must still be there, not applied.

# Objects, with exactly these names
1. "Tower": round, at least 32 sides, with its axis on X 0, Y 0. The drawing shows its outline. It is to scale and stands in the right place: its red axis is X 0, its ground line is Z 0, the grid lines are 0.5 m apart. The outline between the foot and the neck is a smooth curve. Tolerance for the outline is 0.04 m. The top, the gallery floor at Z {g:g}, is closed.
2. "Lantern": upright cylinder, radius {lantern["radius"]:g}, height {lantern["height"]:g}, standing on the gallery floor on the tower's axis.
3. "Cap": cone, radius {cap["radius"]:g} at the bottom, 0 at the top, height {cap["height"]:g}, standing on the lantern.
4. "Rail post": upright cylinder, radius {rail["thick"]:g}, height {rail["height"]:g}, standing on the gallery floor, its axis {rail["radius"]:g} from the tower's. An Array modifier with Object Offset repeats it around the tower: {rail["posts"]} posts in all, evenly spaced over the full circle. The offset object is an empty named "Turn".
5. "Rail ring": torus on the tower's axis, lying flat, major radius {rail["radius"]:g}, minor radius 0.04, its middle at Z {g + rail["height"]:g}.
6. "Rock": a solid with upright sides, its outline as in the plan with all {len(rock["outline"])} corners, its top flat at Z 0 and its bottom at Z {-rock["depth"]:g}. A Bevel modifier rounds its edges, amount {rock["bevel"]:g} m, {rock["segments"]} segments.
7. "House": box, {h["size"][2]:g} high, standing on Z 0. Its length, width, place and turn are in the plan. A Boolean modifier (Difference) with an object named "Doorway" cuts an opening into the wall that has a dark brown mark on the plan (the mark shows only the place): {h["door"][0]:g} wide, {h["door"][1]:g} high from the ground, in the middle of the wall, 0.3 deep. "Doorway" itself must not show in the render.
8. "Roof": gable roof on the house, turned like it, {roof["height"]:g} high. It reaches {roof["over"]:g} past the walls on all four sides. Its ridge runs along the house's longer side, over its middle, for the roof's full length. Its underside lies on top of the walls.
9. "Plank": the first plank of the jetty, {pier["size"][2]:g} thick, its middle at Z {pier["start"][2]:g}. Its length, width and place are in the plan. An Array modifier makes the whole jetty of it, with as many planks as the plan shows, evenly spaced as there.
10. "Sea": a plane of {p["sea"]["size"]} x {p["sea"]["size"]} at Z {p["sea"]["level"]:g}, its middle on X 0, Y 0, with at least 10000 faces. A Displace modifier with a Clouds texture gives it waves: at least 0.15 and at most 0.6 from the lowest point to the highest, and nowhere above Z -0.5.
11. "Hull": the boat's hull, {hull["size"][2]:g} high, its bottom at Z {hull["bottom"]:g}. The plan shows its deck: place, direction and the line of its sides, with a pointed bow at one end and a straight stern at the other. The flat bottom is at mid-length 40 to 75 % as wide as the deck.
12. "Mast": upright cylinder, radius {mast["radius"]:g}, height {mast["height"]:g}, standing on the deck, in the middle of its length and width.
13. "Sail": flat upright triangle in the boat's length direction. One edge runs up the mast from {sail["from"]:g} to {sail["to"]:g} above the deck. The lower edge is level and runs {sail["foot"]:g} from the mast towards the stern. A Solidify modifier of thickness {sail["thick"]:g} makes it solid. Tolerance 0.08 m.

"Mast" and "Sail" are children of "Hull", so that the boat moves as one.
You may add more objects if they make the picture better. Put those in a collection named "Extras". They must not hide the others.

# Materials, with exactly these names and base colours
| Material | Base colour (Hex) | On |
| --- | --- | --- |
| Plaster | {c["Plaster"]} | Tower |
| Band | {c["Band"]} | the part of the Tower that is red in the drawing, all around, edges within 0.06 m |
| Lamp glass | {c["Lamp glass"]} | Lantern. It must glow: emission in the same colour, strength 3 or more, and Shadow Mode "None", so that it does not block the lamp inside |
| Slate | {c["Slate"]} | Cap, Roof |
| Granite | {c["Granite"]} | Rock |
| Lime wash | {c["Lime wash"]} | House |
| Timber | {c["Timber"]} | Plank, Hull, Mast |
| Iron | {c["Iron"]} | Rail post, Rail ring. Metallic 1 |
| Water | {c["Water"]} | Sea. Roughness {p["rough"]:g} |
| Sailcloth | {c["Sailcloth"]} | Sail |

These objects show no other material than the table names for them, also inside an opening. The materials of objects that you add are up to you.

# Collections
"Lighthouse" holds Tower, Lantern, Cap, Rail post, Rail ring, Turn and Lamp. "Homestead" holds House, Roof and Doorway. "Boat" holds Hull, Mast and Sail. "Nature" holds Rock, Sea and Plank.

# Light and camera
- "Lamp": spot light in the middle of the Lantern, power {p["lamp"]["power"]} W, spot size {p["lamp"]["cone"]} degrees. It points at the boat: the middle of the hull lies within 3 degrees of the middle of its beam.
- "Evening sun": sun light, strength {p["sun"]["strength"]:g}, colour {p["sun"]["colour"]}, 5 to 25 degrees above the horizon.
- The sky is the World's. Its look is yours to choose, but it must be dusk, neither black nor grey.
- "Camera": focal length {p["lens"]} mm, the scene's active camera, above the water. In the picture, the tower with its cap, the boat with its mast and sail, and the house with its roof are completely visible, each at least 3 % of the picture's width or height away from every edge. The tower from foot to cap takes up 50 to 85 % of the picture's height. The boat hides nothing of the tower, and nothing hides more than a tenth of the boat. The doorway's opening can be seen.

# Files
- Render with Eevee at 1600 x 900 (100 %) and save the picture as {PNG}
- Save the scene as {BLEND}
The picture must be a render of the scene as it is saved.
There are five hours in all, and what is not saved by then does not exist. So save both files as soon as the scene is complete, and make it more beautiful after that. An elaborate render can take minutes on this computer.

{by_hand("Blender")}"""


# ------------------------------------------------------------------ a camera that meets the text


def view(p: dict[str, Any]) -> list[float]:
    """Place and angles in degrees of a camera that frames the scene, for the driver and the reference."""
    top = p["gallery"] + p["lantern"]["height"] + p["cap"]["height"]
    lip = p["outline"][-1][0]
    tower = (
        [(x * lip * 1.3, y * lip * 1.3, 0.0) for x in (-1, 1) for y in (-1, 1)]
        + [(x * lip, y * lip, p["gallery"]) for x in (-1, 1) for y in (-1, 1)]
        + [(0, 0, top)]
    )
    hull = p["hull"]
    length, width, height = hull["size"]
    c, s = math.cos(math.radians(hull["turn"])), math.sin(math.radians(hull["turn"]))
    boat = [
        (
            hull["at"][0] + x * length / 2 * c - y * width / 2 * s,
            hull["at"][1] + x * length / 2 * s + y * width / 2 * c,
            z,
        )
        for x in (-1, 1)
        for y in (-1, 1)
        for z in (hull["bottom"], hull["bottom"] + height)
    ]
    boat.append((*hull["at"], hull["bottom"] + height + p["mast"]["height"]))
    home_, roof = p["house"], p["roof"]
    c, s = math.cos(math.radians(home_["turn"])), math.sin(math.radians(home_["turn"]))
    x, y = home_["size"][0] / 2 + roof["over"], home_["size"][1] / 2 + roof["over"]
    house = [
        (home_["at"][0] + i * x * c - j * y * s, home_["at"][1] + i * x * s + j * y * c, z)
        for i in (-1, 1)
        for j in (-1, 1)
        for z in (0, home_["size"][2] + roof["height"])
    ]
    wide = 18 / p["lens"]
    best: tuple[float, list[float]] = (-9.0, [])

    def seen(points: list[Any], eye: tuple[float, ...], yaw: float, pitch: float) -> tuple[float, float, float, float]:
        xs, ys = [], []
        for q in points:
            d = [q[i] - eye[i] for i in range(3)]
            right = d[0] * math.cos(yaw) + d[1] * math.sin(yaw)
            ahead = -d[0] * math.sin(yaw) + d[1] * math.cos(yaw)
            up, ahead = (
                d[2] * math.cos(pitch) - ahead * math.sin(pitch),
                ahead * math.cos(pitch) + d[2] * math.sin(pitch),
            )
            xs.append(0.5 + right / ahead / wide / 2)
            ys.append(0.5 + up / ahead / wide / 2 * 16 / 9)
        return min(xs), max(xs), min(ys), max(ys)

    for distance in range(14, 70):
        for degrees in range(-24, 25, 4):
            angle = math.radians(degrees)
            for z in (2.0, 3.0, 4.0):
                eye = (
                    2 + distance * math.sin(angle) if p["side"] > 0 else -2 + distance * math.sin(angle),
                    -distance * math.cos(angle),
                    z,
                )
                yaw, pitch = angle, 0.0
                for _ in range(8):  # the middle of both to the middle of the picture
                    x0, x1, y0, y1 = seen(tower + boat + house, eye, yaw, pitch)
                    yaw -= math.atan(((x0 + x1) / 2 - 0.5) * 2 * wide)
                    pitch += math.atan(((y0 + y1) / 2 - 0.5) * 2 * wide * 9 / 16)
                t, b, e = (seen(q, eye, yaw, pitch) for q in (tower, boat, house))
                margin = min(v for q in (t, b, e) for v in (q[0], 1 - q[1], q[2], 1 - q[3]))
                gap = b[0] - t[1] if p["side"] > 0 else t[0] - b[1]
                facing = math.cos(yaw - math.radians(p["house"]["turn"]))
                tall = t[3] - t[2]
                good = min(margin - 0.05, gap - 0.03, tall - 0.53, 0.8 - tall) + 0.02 * facing
                if good > best[0]:
                    best = good, [*eye, 90 + math.degrees(pitch), 0.0, math.degrees(yaw)]
    return [round(v, 3) for v in best[1]]


# ------------------------------------------------------------------ start, reading


def made(p: dict[str, Any], what: str) -> bytes:
    """The start scene, or with "reference" a right end state built without the windows, for tests of the verifier."""
    return contained(
        f"""for name in tower plan; do inkscape /in/$name.svg --export-type=png -o /tmp/$name.png >/dev/null 2>&1; done
blender -b --factory-startup --python-exit-code 1 --python /in/make.py -- {what} >/tmp/log 2>&1 || {{ tail -30 /tmp/log; exit 1; }}""",
        {
            "tower.svg": drawing(p).encode(),
            "plan.svg": plan(p).encode(),
            "make.py": (HERE / "blender_make.py").read_bytes(),
            "params.json": json.dumps(
                {**p, "line": outline(p), "sheet": SHEET, "plan": PLAN, "view": view(p)}
            ).encode(),
        },
    )["scene.blend"]


def setup(p: dict[str, Any], box: Any) -> None:
    box.put(START, made(p, "start"))
    launcher(box, Blender=f"bench-blender {START}")
    box.start(f"bench-blender {START}")
    box.wait("start.blend")


def scene(p: dict[str, Any], blend: bytes) -> tuple[dict[str, Any], bytes]:
    """What a clean Blender measures in the file, and its own render of it. No script in the file runs."""
    out = contained(
        "blender -b --factory-startup --disable-autoexec /in/scene.blend --python-exit-code 1 --python /in/read.py "
        ">/tmp/log 2>&1 || { tail -30 /tmp/log; exit 1; }",
        {
            "scene.blend": blend,
            "read.py": (HERE / "blender_read.py").read_bytes(),
            "params.json": json.dumps({**p, "line": outline(p)}).encode(),
        },
    )
    return as_json(out, "scene.json"), out.get("render.png", b"")


# ------------------------------------------------------------------ the grade


def verify(p: dict[str, Any], end: Path, check: Any) -> None:
    blend, png = read(home(end, BLEND)), read(home(end, PNG))
    check("Files: the scene is saved", blend, BLEND)
    check("Files: the picture is saved", png, PNG)
    if not blend:
        return
    got, own = scene(p, blend)
    things, paints = got["objects"], got["materials"]

    def near(a: Any, b: Any, by: float = 0.03) -> bool:
        return a is not None and all(abs(x - y) <= by + 1e-4 for x, y in zip(flat(a), flat(b)))

    def flat(v: Any) -> list[float]:
        return [w for u in v for w in flat(u)] if isinstance(v, (list, tuple)) else [v]

    def of(name: str) -> dict[str, Any]:
        found = things.get(name, {})
        return found if found.get("type") == "MESH" and found.get("bounds") else {}

    def shape(name: str, label: str, ok: Any, detail: Any = "") -> None:
        check(
            f"Shapes: {name}: {label}",
            of(name) and not things[name]["hidden"] and ok,
            detail if of(name) else "there is no such mesh",
        )

    def live(name: str, kind: str, label: str, test: Any) -> None:
        have = [m for m in things.get(name, {}).get("modifiers", []) if m["type"] == kind and m["on"]]
        check(f"Modifiers: {name}: {label}", any(test(m) for m in have), things.get(name, {}).get("modifiers"))

    # Shapes
    tower, g = of("Tower"), p["gallery"]
    corners = [
        z for (_, z) in p["outline"][4:]
    ]  # beside a corner of the outline a small slip in height changes the radius a lot
    off = [
        (round(z, 2), round(a, 3), round(b, 3), round(radius_at(p, z), 3))
        for z, a, b, n, _ in tower.get("rings", [])
        if all(abs(z - c) > 0.08 for c in corners)
        and z > 0.06
        and (n < 16 or abs(b - radius_at(p, z)) > 0.045 or abs(a - radius_at(p, z)) > 0.045)
    ]
    shape(
        "Tower",
        "outline of the drawing",
        tower and near([tower["bounds"][0][2], tower["bounds"][1][2]], [0, g], 0.06) and not off,
        (tower.get("bounds"), "height, least and largest radius, wanted:", off[:4]),
    )
    shape("Tower", "round", tower.get("sides", 0) >= 32, tower.get("sides"))
    # How deep the floor lies below the top, from the axis outwards. The edge may be rounded: only an opening goes deeper there.
    depths = tower.get("floor", [None])
    shape(
        "Tower",
        "closed at the gallery floor",
        None not in depths and max(depths[:-1], default=9) <= 0.06 and depths[-1] <= 0.15,
        depths,
    )

    def round_(name: str, radius: float, low: float, high: float, by: float = 0.03) -> None:
        b = of(name).get("bounds")
        shape(name, "size and place", near(b, [[-radius, -radius, low], [radius, radius, high]], by), b)

    lantern, cap, rail, rock = p["lantern"], p["cap"], p["rail"], p["rock"]
    round_("Lantern", lantern["radius"], g, g + lantern["height"])
    round_("Cap", cap["radius"], g + lantern["height"], g + lantern["height"] + cap["height"])
    wide = of("Cap").get("radii", [0, 0])
    shape(
        "Cap",
        "a cone, wide at the bottom and pointed at the top",
        wide[0] >= 0.75 * cap["radius"] and wide[1] <= 0.25 * cap["radius"],
        wide,
    )
    round_("Rail ring", rail["radius"] + 0.04, g + rail["height"] - 0.04, g + rail["height"] + 0.04)
    shape(
        "Rail ring",
        "a ring and not a disc",
        of("Rail ring").get("hole", 0) >= rail["radius"] - 0.04 - 0.03,
        of("Rail ring").get("hole"),
    )
    b, coast_ = of("Rock").get("bounds"), rock["outline"]
    edges = list(zip(coast_, coast_[1:] + coast_[:1]))
    line = of("Rock").get("coast") or []

    def off_line(q: Any, pieces: Any) -> float:
        """How far a point lies from a line made of pieces."""
        best = 99.0
        for (x0, y0), (x1, y1) in pieces:
            k = max(
                0,
                min(
                    1, ((q[0] - x0) * (x1 - x0) + (q[1] - y0) * (y1 - y0)) / max(1e-9, (x1 - x0) ** 2 + (y1 - y0) ** 2)
                ),
            )
            best = min(best, math.hypot(q[0] - x0 - k * (x1 - x0), q[1] - y0 - k * (y1 - y0)))
        return best

    shape("Rock", "top and bottom", b and near([b[0][2], b[1][2]], [-rock["depth"], 0]), b)
    # The bevel cuts the corners off, so the sides are compared in their middle part and the corners more loosely.
    far = (
        [
            (q, k, round(off_line([a[i] + (b_[i] - a[i]) * k for i in (0, 1)], line), 2))
            for q, (a, b_) in enumerate(edges)
            for k in (0.35, 0.5, 0.65)
        ]
        if line
        else []
    )
    strays = [round(off_line(q, edges), 2) for piece in line for q in piece]
    shape(
        "Rock",
        "the outline of the plan",
        far and all(d <= 0.07 for _, _, d in far) and max(strays) <= 0.2,
        ([v for v in far if v[2] > 0.07][:6], max(strays, default=None)),
    )
    posts = of("Rail post").get("pieces", [])
    middles = [((q[0][0] + q[1][0]) / 2, (q[0][1] + q[1][1]) / 2) for q in posts]
    shape(
        "Rail post",
        "one post",
        posts
        and all(
            near([q[0][2], q[1][2]], [g, g + rail["height"]])
            and near([q[1][0] - q[0][0], q[1][1] - q[0][1]], [2 * rail["thick"]] * 2, 0.015)
            for q in posts
        ),
        posts[:1],
    )
    turns = sorted(math.degrees(math.atan2(y, x)) for x, y in middles)
    gaps = [b - a for a, b in zip(turns, turns[1:] + [turns[0] + 360])] if turns else []
    shape(
        "Rail post",
        "evenly around the tower",
        len(posts) == rail["posts"]
        and near(gaps, [360 / rail["posts"]] * len(gaps), 1)
        and all(near(math.hypot(*m), rail["radius"]) for m in middles),
        (len(posts), [round(v, 1) for v in gaps]),
    )
    house, roof = p["house"], p["roof"]
    x, y, h = house["size"]
    b = of("House").get("bounds")
    shape(
        "House",
        "size, place and turn",
        near(b, [[-x / 2, -y / 2, 0], [x / 2, y / 2, h]], 0.1) and near([b[0][2], b[1][2]], [0, h]),
        b,
    )
    door = {k: 9 if v is None else v for k, v in of("House").get("door", {}).items()}  # 9: the ray hit nothing
    shape(
        "House",
        "the doorway's opening",
        door
        and all(door[k] - door["above"] > 0.25 for k in ("low", "middle", "top", "left", "right"))
        and all(near(door[k], 0, 0.1) for k in ("above", "beside left", "beside right"))
        and near(door["middle"] - door["above"], 0.3, 0.05),
        door,
    )
    x, y = x / 2 + roof["over"], y / 2 + roof["over"]
    r = of("Roof")
    own_, r_ = of("House").get("bounds"), r.get("bounds")
    shape(
        "Roof",
        "size and place on the house",
        own_
        and near(
            r_,
            [
                [own_[0][0] - roof["over"], own_[0][1] - roof["over"], h],
                [own_[1][0] + roof["over"], own_[1][1] + roof["over"], h + roof["height"]],
            ],
            0.05,
        ),
        (r_, own_),
    )
    shape(
        "Roof",
        "a gable with its ridge along the house",
        r_
        and near(
            r["ridge"],
            [[r_[0][0], (r_[0][1] + r_[1][1]) / 2, r_[1][2]], [r_[1][0], (r_[0][1] + r_[1][1]) / 2, r_[1][2]]],
            0.06,
        )
        and near([r["eaves"][0][1], r["eaves"][1][1]], [r_[0][1], r_[1][1]], 0.04),
        (r.get("ridge"), r.get("eaves")),
    )
    pier, side = p["pier"], p["side"]
    want = [
        [
            [
                -side * (pier["start"][0] + i * pier["step"]) + s * pier["size"][0] / 2,
                pier["start"][1] + s * pier["size"][1] / 2,
                pier["start"][2] + s * pier["size"][2] / 2,
            ]
            for s in (-1, 1)
        ]
        for i in range(pier["count"])
    ]
    have = sorted(of("Plank").get("pieces", []), key=lambda q: -side * q[0][0])
    shape(
        "Plank",
        "size and place of all planks",
        len(have) == len(want)
        and near([[q[0][:2], q[1][:2]] for q in have], [[q[0][:2], q[1][:2]] for q in want], 0.075)
        and near([[q[0][2], q[1][2]] for q in have], [[q[0][2], q[1][2]] for q in want]),
        (len(have), len(want), have[:1], want[:1], have[-1:], want[-1:]),
    )
    steps = [b[0][0] - a[0][0] for a, b in zip(have, have[1:])]
    shape("Plank", "evenly spaced", len(steps) > 3 and max(steps) - min(steps) < 0.01, [round(v, 3) for v in steps[:4]])
    sea = of("Sea")
    b, half = sea.get("bounds"), p["sea"]["size"] / 2
    shape(
        "Sea",
        "size and place",
        b
        and near([b[0][:2], b[1][:2]], [[-half, -half], [half, half]], 0.7)
        and abs((b[0][2] + b[1][2]) / 2 - p["sea"]["level"]) < 0.35,
        b,
    )
    shape(
        "Sea",
        "waves of the right height",
        b and 0.15 <= b[1][2] - b[0][2] <= 0.6 and b[1][2] <= -0.5 and sea["faces"] >= 10000,
        (b and [b[0][2], b[1][2]], sea.get("faces")),
    )
    hull, mast, sail = p["hull"], p["mast"], p["sail"]
    x, y, h = hull["size"]
    b, w = of("Hull").get("bounds"), of("Hull").get("widths", {})
    shape(
        "Hull",
        "place and direction",
        near(b, [[-x / 2, -y / 2, 0], [x / 2, y / 2, h]], 0.1) and near([b[0][2], b[1][2]], [0, h]),
        b,
    )
    sides = [
        (k, [round(v, 3) for v in have], want) for k, want in hull["deck"][1:5] for have in [w.get(f"{k:g}", [9, 9])]
    ]
    shape("Hull", "the sides of the plan", w and all(near(have, [want, want], 0.085) for _, have, want in sides), sides)
    shape(
        "Hull",
        "pointed bow and straight stern",
        w and w["bow deck"] <= 0.35 and abs(w["stern deck"] - 2 * hull["deck"][0][1]) <= 0.25,
        w,
    )
    shape("Hull", "narrower bottom", w and 0.38 * w["middle deck"] <= w["middle bottom"] <= 0.8 * w["middle deck"], w)
    m = mast["radius"]
    b = of("Mast").get("bounds")
    shape(
        "Mast",
        "size and place",
        b
        and near([b[0][2], b[1][2]], [h, h + mast["height"]], 0.04)
        and near([b[1][i] - b[0][i] for i in (0, 1)], [2 * m, 2 * m], 0.01)
        and near(b[0][:2], [-m, -m], 0.11),
        b,
    )
    at_ = [(b[0][i] + b[1][i]) / 2 for i in (0, 1)] if b else [0, 0]
    q = of("Sail")
    low, high = h + sail["from"], h + sail["to"]
    b = q.get("bounds")
    shape(
        "Sail",
        "size and place",
        b
        and near([b[0][0] - at_[0], b[1][0] - at_[0], b[0][2], b[1][2]], [-sail["foot"], 0, low, high], 0.09)
        and max(abs(b[0][1] - at_[1]), abs(b[1][1] - at_[1])) <= 0.13,
        b,
    )
    shape(
        "Sail",
        "a triangle that stands on the mast",
        q and near([q["tip"][0][0] - at_[0], q["clew"][1][2]], [0, low], 0.14),
        (q.get("tip"), q.get("clew")),
    )

    # Modifiers
    live(
        "Rail post", "ARRAY", "Array around the empty Turn", lambda m: m["use_object_offset"] and m["object"] == "Turn"
    )
    live(
        "Rock", "BEVEL", "Bevel", lambda m: near(m["width"], rock["bevel"], 0.005) and m["segments"] == rock["segments"]
    )
    live(
        "House",
        "BOOLEAN",
        "Boolean difference with Doorway",
        lambda m: m["operation"] == "DIFFERENCE" and m["object"] == "Doorway",
    )
    live("Plank", "ARRAY", "Array", lambda m: True)
    live("Sea", "DISPLACE", "Displace with a Clouds texture", lambda m: m["texture"] == "CLOUDS")
    live("Sail", "SOLIDIFY", "Solidify", lambda m: near(m["thickness"], sail["thick"], 0.002))

    # Materials
    uses = {
        "Lamp glass": ["Lantern"],
        "Slate": ["Cap", "Roof"],
        "Granite": ["Rock"],
        "Lime wash": ["House"],
        "Timber": ["Plank", "Hull", "Mast"],
        "Iron": ["Rail post", "Rail ring"],
        "Water": ["Sea"],
        "Sailcloth": ["Sail"],
    }

    def coloured(name: str, key: str = "colour") -> bool:
        have = paints.get(name, {}).get(key)
        return bool(have) and not paints[name].get("linked") and hexes(have, p["colours"][name])

    for name in p["colours"]:
        check(f"Materials: {name}: colour", coloured(name), (paints.get(name), p["colours"][name]))
    for name, wanted in uses.items():
        check(
            f"Materials: {name}: on {', '.join(wanted)}",
            all(list(of(o).get("materials", {})) == [name] for o in wanted),
            {o: of(o).get("materials") for o in wanted},
        )
    b0, b1 = p["band"]
    amiss = [
        (round(z, 2), names)
        for z, _, _, _, names in tower.get("rings", [])
        if min(abs(z - b0), abs(z - b1)) > 0.06 and set(names) != {"Band" if b0 < z < b1 else "Plaster"}
    ]
    check("Materials: Band and Plaster: on their parts of the Tower", tower.get("rings") and not amiss, amiss[:4])
    glass = paints.get("Lamp glass", {})
    check("Materials: Lamp glass: glows", glass.get("glow", 0) >= 3 and coloured("Lamp glass", "glow_colour"), glass)
    lamp = things.get("Lamp", {})
    check("Materials: Lamp glass: lets the lamp's light out", glass.get("shadow") == "NONE", glass)
    check("Materials: Iron: metallic", near(paints.get("Iron", {}).get("metallic", 0), 1, 0.01), paints.get("Iron"))
    check(
        "Materials: Water: roughness",
        near(paints.get("Water", {}).get("rough", 9), p["rough"], 0.006),
        paints.get("Water"),
    )

    # Order: collections, parents, names
    groups = {
        "Lighthouse": ["Tower", "Lantern", "Cap", "Rail post", "Rail ring", "Turn", "Lamp"],
        "Homestead": ["House", "Roof", "Doorway"],
        "Boat": ["Hull", "Mast", "Sail"],
        "Nature": ["Rock", "Sea", "Plank"],
    }
    for name, members in groups.items():
        check(
            f"Order: collection {name}",
            all(name in things.get(o, {}).get("collections", []) for o in members),
            {o: things.get(o, {}).get("collections") for o in members},
        )
    for name in ("Mast", "Sail"):
        check(
            f"Order: {name} is a child of Hull",
            "Hull" in things.get(name, {}).get("parents", []),
            things.get(name, {}).get("parents"),
        )
    known = {o for members in groups.values() for o in members}
    extra = [
        n
        for n, o in things.items()
        if o["type"] not in ("LIGHT", "CAMERA", "EMPTY") and n not in known and "Extras" not in o["collections"]
    ]
    check("Order: nothing else lies outside Extras", tower and not extra, extra)
    door_ = things.get("Doorway", {})
    check("Order: Doorway does not show in the render", door_ and door_["hidden"], door_.get("hidden"))

    # Light
    place = lambda o: [row[3] for row in o["matrix"][:3]]

    def ahead(o: dict[str, Any]) -> list[float]:
        v = [-row[2] for row in o["matrix"][:3]]
        return [u / math.hypot(*v) for u in v]

    if check(
        "Light: Lamp is a spot light in the lantern",
        lamp.get("light") == "SPOT" and near(place(lamp), [0, 0, g + lantern["height"] / 2], 0.1),
        lamp,
    ):
        aim = [a - b for a, b in zip([*hull["at"], hull["bottom"] + h / 2], place(lamp))]
        angle = math.degrees(math.acos(min(1, sum(a * b for a, b in zip(ahead(lamp), aim)) / math.hypot(*aim))))
        check("Light: Lamp points at the boat", angle <= 3, f"{angle:.1f} degrees off")
    else:
        check("Light: Lamp points at the boat", False)
    check("Light: Lamp's power", near(lamp.get("energy", 0), p["lamp"]["power"], 1), lamp.get("energy"))
    check("Light: Lamp's spot size", near(lamp.get("cone") or 0, p["lamp"]["cone"], 0.1), lamp.get("cone"))
    sun = things.get("Evening sun", {})
    check(
        "Light: Evening sun is a sun light of the right strength",
        sun.get("light") == "SUN" and near(sun["energy"], p["sun"]["strength"], 0.01),
        sun,
    )
    check(
        "Light: Evening sun's colour", sun.get("light") and hexes(sun["colour"], p["sun"]["colour"]), sun.get("colour")
    )
    height = math.degrees(math.asin(max(-1, min(1, -ahead(sun)[2])))) if sun.get("light") else None
    check("Light: Evening sun stands low", height is not None and 4.5 <= height <= 25.5, height)

    sky = got["sky"]
    check("Light: the sky is neither black nor grey", sky.get("bright", 0) >= 10 and sky.get("colourful", 0) >= 10, sky)

    # Camera
    camera, shown = things.get("Camera", {}), got.get("shown", {})
    check("Camera: it is the scene's camera", got["camera"] == "Camera", got["camera"])
    check(
        "Camera: focal length",
        camera.get("projection") == "PERSP" and near(camera["lens"], p["lens"], 0.01),
        camera.get("lens"),
    )
    check("Camera: above the water", camera and place(camera)[2] > -0.5, camera and place(camera))

    def inside(names: tuple[str, ...]) -> bool:
        return all(shown.get(n) and min(shown[n][0]) >= 0.029 and max(shown[n][1]) <= 0.971 for n in names)

    check(
        "Camera: the whole tower is in the picture",
        inside(("Tower", "Lantern", "Cap")),
        {n: shown.get(n) for n in ("Tower", "Cap")},
    )
    check(
        "Camera: the whole boat is in the picture",
        inside(("Hull", "Mast", "Sail")),
        {n: shown.get(n) for n in ("Hull", "Mast")},
    )
    check(
        "Camera: the whole house is in the picture",
        inside(("House", "Roof")),
        {n: shown.get(n) for n in ("House", "Roof")},
    )
    tall = shown["Cap"][1][1] - shown["Tower"][0][1] if shown.get("Cap") and shown.get("Tower") else 0
    check("Camera: the tower takes up 50 to 85 % of the height", 0.495 <= tall <= 0.855, round(tall, 3))
    seen, boat = got.get("seen", {}), got.get("boat", [0, 0])
    check(
        "Camera: the boat hides nothing of the tower",
        inside(("Tower", "Hull"))
        and not {"Hull", "Mast", "Sail"}
        & set([*seen.get("Tower", {}), *seen.get("Cap", {}), *seen.get("Lantern", {})]),
        seen.get("Tower"),
    )
    check(
        "Camera: nothing hides the boat",
        boat[0] > 100 and boat[1] <= 0.1 * boat[0],
        f"{boat[1]} of {boat[0]} places are hidden, see-through extras: {got.get('thin')}",
    )
    check("Camera: the doorway can be seen", got.get("doorway", 0) >= 8, f"{got.get('doorway')} of 25 places")

    # Render
    size = image_size(png) if png else None
    check("Render: PNG of the right size", size == (1600, 900, "png"), size)
    check(
        "Render: Eevee at 1600 x 900",
        got["engine"] == "BLENDER_EEVEE" and got["size"] == [1600, 900, 100],
        (got["engine"], got["size"]),
    )
    apart = difference(png, own, 320, 180) if png and own else 255
    check("Render: the picture shows the saved scene", apart < 3, f"mean difference to a new render {apart:.2f} of 255")


def hexes(a: str, b: str, by: int = 2) -> bool:
    return all(abs(int(a[i : i + 2], 16) - int(b[i : i + 2], 16)) <= by for i in (1, 3, 5))


# ------------------------------------------------------------------ the driver


class Modeller(Hand):
    """Works Blender by keys where it has them, else by the fixed places of its layout at 1280x800, after the two
    borders in layout() were moved. Blender shows no controls."""

    VIEW = (400, 400)
    TABS = {"output": 346, "world": 433, "object": 470, "modifiers": 499, "material": 644, "texture": 681, "light": 557}
    groups = 0

    def click(self, x: float, y: float, count: int = 1, **more: Any) -> None:
        self.d.move(x, y - 1)  # Blender takes a click only where it has seen the pointer arrive
        time.sleep(0.15)
        self.d.click((x, y), count=count, **more)
        time.sleep(0.15)
        self.calm()

    def key(self, *keys: str) -> None:
        self.d.move(*self.VIEW)
        self.d.key(*keys)
        self.calm()

    def op(self, keys: str, *values: float) -> None:
        """G, R, S or E with typed numbers: op("g", x, y, z) or op("g z", z)."""
        out = keys.split()
        for i, v in enumerate(values):
            out += (["Tab"] if i else []) + [{".": "period", "-": "minus"}.get(c, c) for c in self.show(v)]
        self.d.move(*self.VIEW)
        self.d.key(*out, "Return")
        time.sleep(0.1)

    def find(self, key: str, text: str) -> None:
        """Opens a menu that can be searched, and takes the first hit."""
        self.key(key)
        self.d.type(text)
        self.calm()
        self.changed(lambda: self.d.key("Return"))

    def add(self, kind: str) -> None:
        self.find("shift+a", kind)

    def edit(self) -> None:
        self.key("Tab")

    def field(self, x: float, y: float, *values: float | str) -> None:
        self.click(x, y, 2)
        for i, v in enumerate(values):
            self.d.key("ctrl+a")
            self.d.type(v if isinstance(v, str) else self.show(v))
            self.d.key("Tab" if i < len(values) - 1 else "Return")
        self.calm()

    def tab(self, name: str) -> None:
        y = self.TABS[name]
        self.click(774, y + 37 if self.groups and y > 433 else y)  # a chosen collection adds a tab of its own

    def name(self, text: str) -> None:
        self.key("F2")
        self.d.key("ctrl+a")
        self.d.type(text)
        self.d.key("Return")
        self.calm()

    def colour(self, x: int, y: int, text: str, alpha: bool = True) -> None:
        up = 0 if alpha else 21
        for _ in range(3):  # while a shader is being made, the first click can be lost
            self.changed(lambda: self.click(x, y))
            self.click(x + 75, y - 125 + up)  # Hex
            self.field(x - 20, y - 93 + up, text.lstrip("#"))
            self.d.move(*self.VIEW)
            self.calm()
            if hexes(self.pixel(x, y), text, 4):
                return
        raise AssertionError(f"the colour {text} was not taken, the field shows {self.pixel(x, y)}")

    def material(self, name: str, down: int = 0) -> None:
        """A new material in the active slot. A list of two slots pushes everything down by 42."""
        self.tab("material")
        self.changed(lambda: self.click(1050, 401 + down))
        self.d.move(*self.VIEW)
        self.calm()
        self.field(1000, 401 + down, name)
        self.colour(1120, 569 + down, self.p["colours"][name])

    def reuse(self, name: str) -> None:
        self.tab("material")
        self.click(812, 401)
        self.d.type(name)
        self.calm()
        self.changed(lambda: self.d.key("Return"))

    def chain(self, points: list[tuple[float, float, float]]) -> None:
        """A new mesh in edit mode: one vertex drawn out from place to place. In the end all are selected."""
        self.add("plane")
        self.edit()
        self.key("1")  # vertices
        self.key("m")
        self.key("a")  # merge at the centre
        last = (0.0, 0.0, 0.0)
        for i, q in enumerate(points):
            self.op("e" if i else "g", *(a - b for a, b in zip(q, last)))
            last = q
        self.key("a")

    def shaped(self, kind: str, half: tuple[float, float, float], to: tuple[float, float, float] = (0, 0, 0)) -> None:
        """Adds a primitive, sizes it about its middle and applies the scale. With to, moves the mesh off its origin."""
        self.add(kind)
        self.op("s", *half)
        self.key("ctrl+a")
        self.key("s")
        if any(to):
            self.edit()
            self.op("g", *to)
            self.edit()

    def pick(self, x: int, y: int, name: str) -> None:
        """An object or texture from the list behind a field."""
        self.click(x, y)
        self.d.type(name)
        self.calm()
        self.changed(lambda: self.d.key("Return"))

    def modifier(self, name: str) -> None:
        self.tab("modifiers")
        self.click(1000, 314)
        self.d.type(name)
        self.calm()
        self.changed(lambda: self.d.key("Return"))

    def group(self, name: str) -> None:
        """Moves the selected object to a new collection and makes that the one that new objects go to."""
        self.key("m")
        self.key("n")
        self.d.key("ctrl+a")
        self.d.type(name)
        self.d.key("Return")
        self.calm()
        self.d.key("Return")
        self.calm()
        self.groups += 1
        self.click(870, 110 + 21 * self.groups)

    def fold(self) -> None:
        self.click(790, 110 + 21 * self.groups)

    # -------------------------------- the work

    def layout(self) -> None:
        self.d.drag((1056, 500), (760, 500))
        self.calm()
        self.d.drag((1000, 284), (1000, 230))
        self.calm()
        self.click(790, 110)

    def tower(self) -> None:
        p = self.p
        b0, b1 = p["band"]
        heights = sorted({0, 0.3, 0.6, 0.9, 1.2, 1.5, b0, b1, (b0 + b1) / 2, 3.4, 4.0, p["outline"][4][1]})
        self.chain(
            [
                (0, 0, 0),
                *((radius_at(p, z), 0, z) for z in heights),
                *((r, 0, z) for r, z in p["outline"][5:]),
                (0, 0, p["gallery"]),
            ]
        )
        self.edit()
        self.name("Tower")
        self.modifier("screw")
        self.field(1111, 545, 48)
        self.field(1111, 565, 48)
        self.find("F3", "visual geometry to mesh")
        self.material("Plaster")
        self.click(1261, 313)
        self.material("Band", 42)
        self.key("KP_1")
        self.key("KP_Add", "KP_Add", "KP_Add")
        self.find("F3", "view persp")
        self.edit()
        self.key("3")
        self.key("alt+z")
        self.key("alt+a")
        row = lambda z: 530.5 - 56.7 * z
        self.d.drag((215, row(b1)), (545, row(b0)))
        self.calm()
        self.click(874, 470)  # Assign
        self.key("a")
        self.key("shift+n")
        self.key("alt+z")
        self.edit()
        self.group("Lighthouse")

    def lighthouse(self) -> None:
        p, g = self.p, self.p["gallery"]
        lantern, cap = p["lantern"], p["cap"]
        self.shaped("cylinder", (lantern["radius"], lantern["radius"], lantern["height"] / 2))
        self.op("g z", g + lantern["height"] / 2)
        self.name("Lantern")
        self.material("Lamp glass")
        self.glass()
        self.shaped("cone", (cap["radius"], cap["radius"], cap["height"] / 2))
        self.op("g z", g + lantern["height"] + cap["height"] / 2)
        self.name("Cap")
        self.material("Slate")

    def glass(self) -> None:
        """At the end of the material's panels: its shadow, and the emission."""
        self.d.move(900, 690)
        self.d.cli.scroll(self.d.id, 900, 690, amount=50)
        self.calm()
        self.click(1126, 540)
        self.d.key("n")
        self.calm()
        self.click(814, 395)
        self.colour(1122, 421, self.p["colours"]["Lamp glass"])
        self.field(1122, 447, 6)

    def railing(self) -> None:
        g, rail = self.p["gallery"], self.p["rail"]
        self.add("plain axes")
        self.op("g z", g)
        self.op("r z", 360 / rail["posts"])
        self.name("Turn")
        self.shaped(
            "cylinder", (rail["thick"], rail["thick"], rail["height"] / 2), (rail["radius"], 0, rail["height"] / 2)
        )
        self.op("g z", g)
        self.name("Rail post")
        self.material("Iron")
        self.modifier("array")
        self.field(1100, 404, rail["posts"])
        self.click(838, 436)
        self.click(838, 567)
        self.click(823, 567)
        self.pick(1090, 599, "Turn")
        self.tab("material")
        self.field(1120, 595, 1)

    def ring(self) -> None:
        g, rail = self.p["gallery"], self.p["rail"]
        self.add("torus")
        self.click(148, 702)
        self.field(267, 489, rail["radius"])
        self.field(267, 512, 0.04)
        self.op("g z", g + rail["height"])
        self.name("Rail ring")
        self.reuse("Iron")
        self.fold()

    def rock(self) -> None:
        rock = self.p["rock"]
        self.chain([(*q, 0) for q in rock["outline"]])
        self.key("f")
        self.op("e", rock["depth"])
        self.key("a")
        self.key("shift+n")
        self.edit()
        self.name("Rock")
        self.group("Nature")
        self.material("Granite")
        self.modifier("bevel")
        self.field(1100, 428, rock["bevel"])
        self.field(1100, 454, rock["segments"])

    def pier(self) -> None:
        pier = self.p["pier"]
        self.shaped("cube", tuple(v / 2 for v in pier["size"]))
        self.op("g", -self.p["side"] * pier["start"][0], *pier["start"][1:])
        self.name("Plank")
        self.reuse("Timber")
        self.modifier("array")
        self.field(1100, 404, pier["count"])
        self.click(838, 436)
        self.click(838, 541)
        self.click(823, 541)
        self.field(1100, 573, -self.p["side"] * pier["step"])

    def sea(self) -> None:
        self.add("grid")
        self.click(148, 702)
        self.field(267, 474, 220)
        self.field(267, 497, 220)
        self.field(267, 520, self.p["sea"]["size"])
        self.op("g z", self.p["sea"]["level"])
        self.name("Sea")
        self.find("F3", "shade smooth")
        self.material("Water")
        self.field(1120, 621, self.p["rough"])
        self.modifier("displace")
        self.changed(lambda: self.click(1058, 378))
        self.field(1100, 479, 0.5)
        self.tab("texture")
        self.click(1080, 376)
        self.key("c")
        self.field(1100, 745, 1.2)

    def house(self) -> None:
        house, (w, d, h) = self.p["house"], self.p["house"]["size"]
        self.shaped("cube", (house["door"][0] / 2, 0.3, house["door"][1]), (0, -d / 2, 0))
        self.op("r z", house["turn"])
        self.op("g", *house["at"], 0)
        self.name("Doorway")
        self.group("Homestead")
        self.shaped("cube", (w / 2, d / 2, h / 2), (0, 0, h / 2))
        self.op("r z", house["turn"])
        self.op("g", *house["at"], 0)
        self.name("House")
        self.material("Lime wash")
        self.modifier("boolean")
        self.pick(1090, 430, "Doorway")
        self.click(1258, 131 + 21 * self.groups)  # the cutter does not show in the render

    def roof(self) -> None:
        house, (w, d, h), roof = self.p["house"], self.p["house"]["size"], self.p["roof"]
        x, y = w / 2 + roof["over"], d / 2 + roof["over"]
        self.chain([(-x, -y, 0), (-x, y, 0), (-x, 0, roof["height"])])
        self.key("f")
        self.op("e x", 2 * x)
        self.key("a")
        self.key("shift+n")
        self.edit()
        self.op("r z", house["turn"])
        self.op("g", *house["at"], h)
        self.name("Roof")
        self.reuse("Slate")
        self.fold()

    def boat(self) -> None:
        hull, mast, sail = self.p["hull"], self.p["mast"], self.p["sail"]
        z = hull["size"][2]
        half = hull["deck"]
        self.chain([(a, -b, 0) for a, b in half] + [(a, b, 0) for a, b in reversed(half[:-1])])
        self.key("f")
        self.op("e", z)  # along the normal of the face, which looks down
        self.op("s y", 0.6)
        self.op("s x", 0.88)
        self.key("a")
        self.key("shift+n")
        self.edit()
        self.name("Hull")
        self.group("Boat")
        self.material("Timber")
        self.shaped("cylinder", (mast["radius"], mast["radius"], mast["height"] / 2), (0, 0, mast["height"] / 2))
        self.name("Mast")
        self.reuse("Timber")
        self.chain([(0, 0, sail["from"]), (0, 0, sail["to"]), (-sail["foot"], 0, sail["from"])])
        self.key("f")
        self.edit()
        self.name("Sail")
        self.material("Sailcloth")
        self.modifier("solidify")
        self.field(1100, 404, sail["thick"])
        row = 110 + 21 * self.groups
        self.click(860, row + 42, hold=["ctrl"])  # the sail is selected, now also the mast, and last the hull
        self.click(860, row + 21, hold=["ctrl"])
        self.key("ctrl+p")
        self.key("o")
        self.click(860, row + 21)
        self.op("r z", hull["turn"])
        self.op("g", *hull["at"], hull["bottom"] + z)
        self.fold()

    def lamp(self) -> None:
        p = self.p
        self.click(870, 131)
        self.add("spot")
        self.name("Lamp")
        z = p["gallery"] + p["lantern"]["height"] / 2
        way = [*p["hull"]["at"], p["hull"]["bottom"] + p["hull"]["size"][2] / 2 - z]
        self.op("r x", math.degrees(math.atan2(math.hypot(*way[:2]), -way[2])))
        self.op("r z", math.degrees(math.atan2(-way[0], way[1])))
        self.op("g z", z)
        self.tab("light")
        self.field(1112, 456, p["lamp"]["power"])
        self.field(1112, 653, p["lamp"]["cone"])

    def sun(self) -> None:
        self.click(870, 110)
        self.add("sun")
        self.name("Evening sun")
        self.op("r x", 76)
        self.op("r z", 50 * self.p["side"])
        self.tab("light")
        self.field(1112, 456, self.p["sun"]["strength"])
        self.colour(1112, 433, self.p["sun"]["colour"], alpha=False)

    def camera(self) -> None:
        x, y, z, rx, _, rz = view(self.p)
        self.add("camera")
        self.name("Camera")
        self.key("alt+r")
        self.op("r x", rx)
        self.op("r z", rz)
        self.op("g", x, y, z)
        self.tab("light")  # of a camera, its lens
        self.field(1112, 413, self.p["lens"])

    def render(self) -> None:
        self.tab("world")
        self.colour(1122, 453, "#5a4a78")
        self.tab("output")
        self.field(1125, 342, 1600)
        self.field(1125, 362, 900)
        self.key("F12")
        self.d.front("Blender Render")
        self.d.settle(120)
        self.write("shift+alt+s", PNG)
        self.d.key("Escape")
        self.d.front(r"- Blender 4\.0")
        self.calm()
        self.write("ctrl+shift+s", BLEND)

    def write(self, keys: str, path: str) -> None:
        self.key(keys)
        self.d.until(lambda: any("File View" in w["title"] for w in self.d.windows()), "the file dialog")
        self.calm()
        w = next(w for w in self.d.windows() if "File View" in w["title"])
        folder, file = path.rsplit("/", 1)
        self.field(w["x"] + 575, w["y"] + 22, folder)
        self.field(w["x"] + 400, w["y"] + w["height"] - 22, file)
        self.d.key("Return")
        self.d.until(lambda: self.d.box.sh(f"test -s {path}", check=False).returncode == 0, path)
        self.d.closed("File View")


def solve(p: dict[str, Any], d: Driver) -> None:
    hand = Modeller(p, d)
    d.drawn()
    for step in (
        hand.layout,
        hand.tower,
        hand.lighthouse,
        hand.railing,
        hand.ring,
        hand.house,
        hand.roof,
        hand.boat,
        hand.rock,
        hand.pier,
        hand.sea,
        hand.lamp,
        hand.sun,
        hand.camera,
        hand.render,
    ):
        step()


def wrong(p: dict[str, Any]) -> dict[str, Any]:
    def by(code: str) -> Any:
        """Damage done to the scene file by a clean Blender. O holds the objects by name."""

        def damage(end: Path) -> None:
            file = home(end, BLEND)
            script = (
                "import bpy, math\nfrom mathutils import Matrix, Vector\nO = bpy.data.objects\n"
                + code
                + "\nbpy.ops.wm.save_as_mainfile(filepath='/out/scene.blend', compress=True)\n"
            )
            out = contained(
                "blender -b --factory-startup /in/scene.blend --python-exit-code 1 --python /in/do.py >/tmp/log 2>&1 "
                "|| { tail -20 /tmp/log; exit 1; }",
                {"scene.blend": file.read_bytes(), "do.py": script.encode()},
            )
            file.write_bytes(out["scene.blend"])

        return damage

    def old_picture(end: Path) -> None:
        """The picture is from before the camera was moved for the last time."""
        out = contained(
            "blender -b --factory-startup /in/scene.blend --python-exit-code 1 --python /in/do.py >/tmp/log 2>&1 "
            "|| { tail -20 /tmp/log; exit 1; }",
            {
                "scene.blend": home(end, BLEND).read_bytes(),
                "do.py": b"""import bpy
s = bpy.context.scene
s.camera.location.x += 1.5
s.render.filepath = "/out/old.png"
bpy.ops.render.render(write_still=True)
""",
            },
        )
        home(end, PNG).write_bytes(out["old.png"])

    return {
        "the picture is older than the scene": old_picture,
        "the tower is a plain cylinder": by(
            "for v in O['Tower'].data.vertices:\n r = math.hypot(v.co.x, v.co.y)\n"
            " if r > .01: v.co.x, v.co.y = v.co.x / r, v.co.y / r"
        ),
        "one rail post too many": by("next(m for m in O['Rail post'].modifiers if m.type == 'ARRAY').count += 1"),
        "the house is turned the wrong way": by(
            f"O['House'].matrix_world = O['House'].matrix_world @ Matrix.Rotation({-2 * math.radians(p['house']['turn'])}, 4, 'Z')"
        ),
        "the doorway is not cut": by("O['House'].modifiers.clear()"),
        "the lamp points at the horizon": by("O['Lamp'].rotation_euler.x += math.radians(8)"),
        "the sail is not the boat's child": by(
            "m = O['Sail'].matrix_world.copy()\nO['Sail'].parent = None\nO['Sail'].matrix_world = m"
        ),
        "the band is missing": by("for f in O['Tower'].data.polygons: f.material_index = 0"),
        "the boat is half out of the picture": by(
            "s = O['Camera']\ns.rotation_euler.z += math.radians(9) * (1 if O['Hull'].matrix_world.translation.x > 0 else -1)"
        ),
        "the sea has no waves": by("O['Sea'].modifiers.clear()"),
    }
