"""Tools that send real pointer and keyboard input to the screen, as a person at the desktop would."""
import math
from typing import Any

import driver
import x11
from answer import Problem

HOLD_MS = 10_000  # longer than any press-and-hold gesture, short enough that the next command is not left waiting
CLICKS, WHEEL_STEPS = 3, 50  # the most that Cua Driver sends in one call. It leaves out the rest without a word
DRAG_SPEED = 600  # pixels a second of a drag through several points: 10 for each frame of a 60 Hz canvas


def send(tool: str, **arguments: Any) -> None:
    x11.remember()
    driver.call(tool, target={"kind": "desktop", "display_id": "primary"}, **arguments)


def click(at: tuple[int, int], button: str = "left", count: int = 1, hold: list[str] = []) -> str:
    x, y = at
    x11.on_screen((x, y))
    if not 1 <= count <= CLICKS:
        raise Problem(f"count must be between 1 and {CLICKS}. Nothing was sent.")
    send("click", x=x, y=y, button=button, count=count, modifier=hold)
    return f"Sent {button} click x{count} at {x},{y}"


def move(at: tuple[int, int]) -> str:
    x, y = at
    x11.on_screen((x, y))
    send("hover", x=x, y=y)
    return f"Moved the pointer to {x},{y}"


def drag(points: list[tuple[int, int]]) -> str:
    if len(points) < 2:
        raise Problem("A drag needs at least two points. Nothing was sent.")
    x11.on_screen(*points)
    (from_x, from_y), (to_x, to_y) = points[0], points[-1]
    if len(points) == 2:
        send("drag", from_x=from_x, from_y=from_y, to_x=to_x, to_y=to_y)
        return f"Sent drag from {from_x},{from_y} to {to_x},{to_y}"
    # The driver drags in straight lines only, and one line after another would be several strokes.
    x11.remember()
    x11.drag([(x, y) for x, y in points], sum(math.dist(a, b) for a, b in zip(points, points[1:])) / DRAG_SPEED)
    return f"Sent drag from {from_x},{from_y} to {to_x},{to_y} through {len(points) - 2} points"


def scroll(at: tuple[int, int], direction: str = "down", amount: int = 3) -> str:
    x, y = at
    x11.on_screen((x, y))
    if amount < 1:
        raise Problem("amount must be at least 1. Nothing was sent.")
    for sent in range(0, amount, WHEEL_STEPS):
        send("scroll", x=x, y=y, direction=direction, amount=min(WHEEL_STEPS, amount - sent))
    return f"Sent {amount} wheel steps {direction} at {x},{y}"


def write(text: str) -> str:
    try:
        # Without a delay the driver sends keys in batches, and Blender then takes "oo" for one held key.
        send("type_text", text=text, literal=True, delay_ms=10)
    except Problem as problem:
        if "a modifier key is held" not in str(problem):
            raise
        raise Problem("Nothing was typed, because ctrl, shift, alt or another modifier key is held down. Release it "
                      "first. For combinations such as ctrl+a use key.") from None
    return f"Typed {len(text)} characters"


def key(keys: list[str], hold_ms: int = 0) -> str:
    if not 0 <= hold_ms <= HOLD_MS:
        raise Problem(f"hold_ms must be between 0 and {HOLD_MS}. Nothing was sent.")
    x11.remember()
    x11.press(keys, hold_ms)
    return f"Held {' '.join(keys)} for {hold_ms} ms" if hold_ms else f"Pressed {' '.join(keys)}"
