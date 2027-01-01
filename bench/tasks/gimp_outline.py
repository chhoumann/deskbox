"""Runs in the reading container, for the scripted driver only: the outline of a product from its true alpha, as polygons
of few corners, each with what it does to the selection. An antenna is a polygon of its own, because GIMP takes corners that
are as close as its two sides for one. Its lower end lies inside the product, with one side longer than the other."""

import json
import subprocess

import numpy as np

raw = subprocess.run(
    ["ffmpeg", "-v", "error", "-i", "/in/alpha.png", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True
).stdout
inside = np.zeros((1102, 902), bool)
inside[1:-1, 1:-1] = np.frombuffer(raw, np.uint8).reshape(1100, 900) > 127
wide = inside.sum(1)
top = int(np.nonzero(wide)[0][0])
low = top + int(np.nonzero(wide[top:] > 16)[0][0])
antenna = []
if low - top > 40:
    rows = np.arange(top + 8, low)
    left = np.polyfit(rows, [np.nonzero(inside[y])[0][0] - 1 for y in rows], 1)
    right = np.polyfit(rows, [np.nonzero(inside[y])[0][-1] for y in rows], 1)
    ends = ((left, low + 28), (left, top), (right, top), (right, low + 8))
    antenna = [["add", [[float(np.polyval(side, y)), float(y - 1)] for side, y in ends]]]
    inside[:low] = False
# Every border between a pixel inside and one outside is a step of one pixel, with the inside on its right.
steps: dict = {}
for y, x in zip(*np.nonzero(inside)):
    for (dy, dx), a, b in (
        ((-1, 0), (x, y), (x + 1, y)),
        ((0, 1), (x + 1, y), (x + 1, y + 1)),
        ((1, 0), (x + 1, y + 1), (x, y + 1)),
        ((0, -1), (x, y + 1), (x, y)),
    ):
        if not inside[y + dy, x + dx]:
            steps.setdefault(a, []).append(b)
loops = []
while steps:
    first = here = next(iter(steps))
    loop = [first]
    while True:
        to = steps[here].pop()
        if not steps[here]:
            del steps[here]
        if to == first:
            break
        loop.append(to)
        here = to
    loops.append(np.array(loop, float) - 1)


def simple(q, by: float):
    """Fewer corners, none further than that from the line that is left (Douglas and Peucker)."""
    if len(q) < 3:
        return q
    a, b = q[0], q[-1]
    d = b - a
    away = (
        np.abs(d[0] * (q[:, 1] - a[1]) - d[1] * (q[:, 0] - a[0])) / max(1e-9, np.hypot(*d))
        if np.hypot(*d) > 0
        else np.hypot(*(q - a).T)
    )
    k = int(away.argmax())
    return np.concatenate([simple(q[: k + 1], by)[:-1], simple(q[k:], by)]) if away[k] > by else np.array([a, b])


def area(q) -> float:
    x, y = q.T
    return float((x * np.roll(y, -1) - y * np.roll(x, -1)).sum() / 2)


loops = sorted((q for q in loops if abs(area(q)) > 60), key=lambda q: -abs(area(q)))
half = [(q + np.roll(q, -1, 0)) / 2 for q in loops]  # middles of the steps, without the stairs
lines = [
    np.concatenate(
        [
            simple(q[: len(q) // 2 + 1], 1.2)[:-1],
            simple(np.concatenate([q[len(q) // 2 :], q[:1]]), 1.2)[:-1],
        ]
    ).tolist()
    for q in half
]
made = [["replace", lines[0]], *antenna, *(["subtract", line] for line in lines[1:])]
json.dump(made, open("/out/outline.json", "w"))
