"""Tools that send real pointer and keyboard input to the screen, as a person at the desktop would."""
import math
from typing import Any

import driver
import x11
from answer import Problem

HOLD_MS = 10_000  # longer than any press-and-hold gesture, short enough that the next command is not left waiting
CLICKS, WHEEL_STEPS = 3, 50  # the most that Cua Driver sends in one call. It leaves out the rest without a word
DRAG_SPEED = 600  # pixels a second: 10 for each frame of a 60 Hz canvas


def send(tool: str, **arguments: Any) -> None:
    x11.remember()
    driver.call(tool, target={"kind": "desktop", "display_id": "primary"}, **arguments)


@x11.alone()
def click(at: tuple[int, int], button: str = "left", count: int = 1, hold: list[str] = []) -> str:
    x, y = at
    x11.on_screen((x, y))
    if not 1 <= count <= CLICKS:
        raise Problem(f"count must be between 1 and {CLICKS}. Nothing was sent.")
    send("click", x=x, y=y, button=button, count=count, modifier=hold)
    x11.arrived(x11.BUTTON_NAMES[button])
    return f"Sent {button} click x{count} at {x},{y}"


@x11.alone()
def move(at: tuple[int, int]) -> str:
    x, y = at
    x11.on_screen((x, y))
    send("hover", x=x, y=y)
    return f"Moved the pointer to {x},{y}"


@x11.alone()
def drag(points: list[tuple[int, int]]) -> str:
    if len(points) < 2:
        raise Problem("A drag needs at least two points. Nothing was sent.")
    x11.on_screen(*points)
    x11.remember()
    x11.drag([(x, y) for x, y in points], sum(math.dist(a, b) for a, b in zip(points, points[1:])) / DRAG_SPEED)
    (from_x, from_y), *way, (to_x, to_y) = points
    through = f" through {len(way)} points" if way else ""
    return f"Sent drag from {from_x},{from_y} to {to_x},{to_y}{through}"


@x11.alone()
def scroll(at: tuple[int, int], direction: str = "down", amount: int = 3) -> str:
    x, y = at
    x11.on_screen((x, y))
    if amount < 1:
        raise Problem("amount must be at least 1. Nothing was sent.")
    for sent in range(0, amount, WHEEL_STEPS):
        send("scroll", x=x, y=y, direction=direction, amount=min(WHEEL_STEPS, amount - sent))
    if direction in ("up", "down"):  # X does not show the buttons of the other two
        x11.arrived(4 if direction == "up" else 5)
    return f"Sent {amount} wheel steps {direction} at {x},{y}"


def one_return(text: str) -> str:
    """The text with each of its line breaks as the one character that presses Return once."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


@x11.alone()
def write(text: str) -> str:
    text = one_return(text)
    try:
        # Without a delay the driver sends keys in batches, and Blender then takes "oo" for one held key.
        send("type_text", text=text, literal=True, delay_ms=10)
    except Problem as problem:
        if "a modifier key is held" not in str(problem):
            raise
        raise Problem("Nothing was typed, because ctrl, shift, alt or another modifier key is held down. Release it "
                      "first. For combinations such as ctrl+a use key.") from None
    return f"Typed {len(text)} characters"


@x11.alone()
def key(keys: list[str], hold_ms: int = 0) -> str:
    if not 0 <= hold_ms <= HOLD_MS:
        raise Problem(f"hold_ms must be between 0 and {HOLD_MS}. Nothing was sent.")
    x11.remember()
    x11.press(keys, hold_ms)
    return f"Held {' '.join(keys)} for {hold_ms} ms" if hold_ms else f"Pressed {' '.join(keys)}"
