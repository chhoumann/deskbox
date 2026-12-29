"""Pictures of the screen, and of what changed on it."""
import struct
import time
import zlib
from pathlib import Path

import x11
from answer import Answer
from x11 import HEIGHT, WIDTH

PARTS = 3  # pictures of one screen at most, for example a control, what it changed and a status line
MARGIN = 28  # pixels around a change: models read pictures in squares of 28, and a changed digit alone says little
TILE = 16  # pixels, less than MARGIN: comparing finer would hardly make the pictures smaller
SEEN = Path("/dev/shm")  # keeps the last screen that each client saw
REACTION = 0.1  # seconds for an app to draw its answer to an input. Most show one after 0.05

Box = tuple[int, int, int, int]  # left, top, right, bottom


def tiles(old: bytes, new: bytes) -> set[tuple[int, int]]:
    """The squares of TILE pixels that differ between two screens."""
    found, line, step = set[tuple[int, int]](), WIDTH * 4, TILE * 4
    for y in range(HEIGHT):
        a, b = old[y * line:(y + 1) * line], new[y * line:(y + 1) * line]
        if a != b:
            found |= {(x, y // TILE) for x in range(WIDTH // TILE)
                      if a[x * step:(x + 1) * step] != b[x * step:(x + 1) * step]}
    return found


def around(tiles: set[tuple[int, int]]) -> list[Box]:
    """At most PARTS boxes, with a margin, around all these squares."""
    found, boxes = set(tiles), list[Box]()
    while found:  # changes whose margins touch are one box
        group, edge = set[tuple[int, int]](), [found.pop()]
        reach = 2 * MARGIN // TILE
        while edge:
            x, y = edge.pop()
            group.add((x, y))
            near = {(i, j) for i in range(x - reach, x + reach + 1) for j in range(y - reach, y + reach + 1)} & found
            found -= near
            edge += near
        xs, ys = [x for x, _ in group], [y for _, y in group]
        boxes.append((max(0, min(xs) * TILE - MARGIN), max(0, min(ys) * TILE - MARGIN),
                      min(WIDTH, (max(xs) + 1) * TILE + MARGIN), min(HEIGHT, (max(ys) + 1) * TILE + MARGIN)))

    def joined(a: Box, b: Box) -> Box:
        return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])

    while len(boxes) > 1:  # join the two that waste least, while there are too many or while it wastes nothing
        waste, one, two = min((area(joined(p, q)) - area(p) - area(q), p, q) for p in boxes for q in boxes if p < q)
        if len(boxes) <= PARTS and waste > 0:
            break
        boxes = [box for box in boxes if box not in (one, two)] + [joined(one, two)]
    return sorted(boxes, key=lambda box: (box[1], box[0]))


def centers(changed: set[tuple[int, int]]) -> str:
    return " and ".join(f"{(left + right) // 2},{(top + bottom) // 2}" for left, top, right, bottom in around(changed))


def area(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def picture(screen: bytes, left: int = 0, top: int = 0, right: int = WIDTH, bottom: int = HEIGHT) -> bytes:
    """The screen, or a part of it, as a PNG file."""
    width, height = right - left, bottom - top
    cut = b"".join(screen[(y * WIDTH + left) * 4:(y * WIDTH + right) * 4] for y in range(top, bottom))
    colors = bytearray(width * height * 3)
    colors[0::3], colors[1::3], colors[2::3] = cut[2::4], cut[1::4], cut[0::4]
    lines = b"".join(b"\0" + colors[y * width * 3:(y + 1) * width * 3] for y in range(height))
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunks = ((b"IHDR", head), (b"IDAT", zlib.compress(lines, 1)), (b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(struct.pack(">I", len(data)) + kind + data
                                           + struct.pack(">I", zlib.crc32(kind + data)) for kind, data in chunks)


def changes(client: str, screen: bytes, full: bool = False) -> tuple[str, list[bytes]]:
    """What this client has not seen yet of the screen, and a line that says so. Most actions change a small part of the
    screen, and an agent pays for every picture. Without a name, a client gets no pictures."""
    if not client:
        return "", []
    seen = SEEN / f"seen-{client}"
    old = seen.read_bytes() if seen.exists() and not full else b""
    seen.write_bytes(screen)
    if not old:
        return "", [picture(screen)]
    if not (boxes := around(tiles(old, screen))):
        return "No screenshot: the screen looks exactly as in your last see. see with full shows it again.", []
    if sum(map(area, boxes)) > WIDTH * HEIGHT / 2:  # little to save, and the whole is easier to read
        return "", [picture(screen)]
    parts = "; ".join(f"{left},{top} to {right},{bottom} (add {left} to x and {top} to y to click in it)"
                      for left, top, right, bottom in boxes)
    return (f"Only what changed since your last see, {len(boxes)} picture{'s'[:len(boxes) > 1]}: {parts}. "
            "The rest of the screen looks as before."), [picture(screen, *box) for box in boxes]


def with_changes(text: str, client: str) -> Answer:
    """The text, and what this client has not seen yet of the screen as it is now."""
    if not client:
        return Answer(text)
    time.sleep(max(0, REACTION - x11.idle()))
    part, pictures = changes(client, x11.screen())
    return Answer("\n".join(filter(None, (text, part))), pictures)
