"""What a script can do on the screen."""
import re
import sys
import time
from typing import Any

import act
import controls
import driver
import still as stillness
import x11
from answer import Problem
from x11 import HEIGHT, WIDTH

LINE = 200  # characters: enough to recognise a line of the script or an input
CHANGED = 0.25  # seconds. For an app to notice a changed keyboard. In tests 0.05 was sometimes too short and 0.1 never
# Seconds for an app to put the keyboard in a field that was clicked, or to say what it holds. A choice, with room for
# busy ones: Inkscape took 0.12, and GTK 4 and Qt 0.03.
ANSWER_SECONDS = 2.0

TYPES = "In a script, type(text) types a text into the app and returns nothing"  # and not the kind of a value

Region = tuple[int, int, int, int]
Place = tuple[float, float] | dict[str, Any]  # a point, or something that a script found


def shorten(text: str, limit: int, left_out: int = 0) -> str:
    """Keeps both ends of a long text: how it began and where it got to."""
    if len(text) <= limit and not left_out:
        return text
    head, tail = text[:limit // 2], text[-(limit // 2):]
    return f"{head}\n({len(text) - len(head) - len(tail) + left_out} characters left out)\n{tail}"


def rgb(color: str) -> tuple[int, int, int]:
    if not re.fullmatch("#[0-9a-fA-F]{6}", color):
        raise Problem(f"{color!r} is not a color such as '#ff0000'")
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def spot(at: Place) -> tuple[float, float]:
    """The point that a script means, if it is on the screen."""
    if isinstance(at, dict):
        at = at["x"], at["y"]
    if not isinstance(at, (tuple, list)) or len(at) != 2:
        raise Problem(f"{at!r} is not a point. A point is (x, y), or what controls, wait_for or blobs found")
    x, y = at
    x11.on_screen((round(x), round(y)))
    return x, y


class Hands:
    """What a script can do. Its public methods are the functions of the script."""

    def __init__(self) -> None:
        self._held: dict[str, list[int]] = {}
        self._sent: list[str] = []
        self._notes: list[str] = []  # what the caller must know even if the script does not print it
        self._unread: list[str] = []  # fields that were filled, but whose app does not say what they hold

    def _line(self) -> int:
        frame = sys._getframe()
        while frame.f_back and frame.f_code.co_filename != "script":
            frame = frame.f_back
        return frame.f_lineno

    def _log(self, text: str) -> None:
        """Comes before every input."""
        x11.remember()
        self._sent.append(f"line {self._line()}: {text}")

    @x11.alone()
    def _release(self) -> None:
        for number in (1, 2, 3):
            x11.button(number, 0)
        for codes in self._held.values():
            x11.send(codes, 0)

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def controls(self, text: str = "") -> list[dict[str, Any]]:
        found = [(label.strip(), place.split()) for label, place in controls.look(0)[2] if place.startswith("@")]
        return [{"text": label, "x": int(place[1]), "y": int(place[2])} for label, place in found
                if text.lower() in label.lower()]

    def wait_for(self, text: str, seconds: float = 10) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while True:
            if found := self.controls(text):
                return found[0]
            for w in driver.windows():
                if text.lower() in w["title"].lower():
                    return {"text": w["title"], "x": w["x"] + w["width"] // 2, "y": w["y"] + w["height"] // 2}
            if time.monotonic() > deadline:
                raise Problem(f"{text!r} did not appear within {seconds} seconds")
            time.sleep(0.05)

    def still(self, quiet: float = stillness.QUIET, seconds: float = stillness.SECONDS) -> dict[str, str]:
        seen = stillness.wait(quiet, seconds)
        if seen["state"] != "settled":
            self._notes.append(f"line {self._line()}, still: {seen['text']}")
        return seen

    def grab(self, region: Region) -> bytes:
        x, y, width, height = map(round, region)
        if width < 1 or height < 1:
            raise Problem(f"The region {region} is empty. Regions are (x, y, width, height).")
        x11.on_screen((x, y), (x + width - 1, y + height - 1))
        return x11.area(x, y, width, height)

    def pixel(self, at: Place) -> str:
        x, y = spot(at)
        blue, green, red, _ = self.grab((round(x), round(y), 1, 1))
        return f"#{red:02x}{green:02x}{blue:02x}"

    def blobs(self, color: str, region: Region = (0, 0, WIDTH, HEIGHT), tolerance: int = 16) -> list[dict[str, Any]]:
        x, y, w, h = map(round, region)  # around a moving target, so it can reach past the edge of the screen
        left, top = max(0, x), max(0, y)
        width, height = min(WIDTH, x + w) - left, min(HEIGHT, y + h) - top
        if width < 1 or height < 1:
            return []
        pixels = self.grab((left, top, width, height))
        # Whole planes at a time, because a loop over pixels takes a second in Python: 1 where a channel fits,
        # and the planes combined as one large number.
        near = -1
        for offset, wanted in zip((2, 1, 0), rgb(color)):
            table = bytes(abs(value - wanted) <= tolerance for value in range(256))
            near &= int.from_bytes(pixels[offset::4].translate(table), "big")
        mask = near.to_bytes(width * height, "big")
        runs: list[tuple[int, int, int]] = []  # row, start, end
        group: list[int] = []  # for each run, one it touches or itself: following these leads to the blob's main run

        def main_run(i: int) -> int:
            while group[i] != i:
                i = group[i]
            return i

        above = 0  # the first run that can touch the next one
        for y in range(height):
            for run in re.finditer(b"\x01+", mask[y * width:(y + 1) * width]):
                start, end, this = *run.span(), len(runs)
                runs.append((y, start, end))
                group.append(this)
                while runs[above][0] < y - 1 or runs[above][0] == y - 1 and runs[above][2] <= start:
                    above += 1
                other = above
                while runs[other][0] == y - 1 and runs[other][1] < end:
                    group[main_run(other)] = this
                    other += 1
        parts: dict[int, list[tuple[int, int, int]]] = {}
        for i, item in enumerate(runs):
            parts.setdefault(main_run(i), []).append(item)
        found = []
        for part in parts.values():
            (y1, _, _), (y2, _, _) = part[0], part[-1]
            x1, x2 = min(start for _, start, _ in part), max(end for _, _, end in part)
            found.append({"x": left + (x1 + x2) // 2, "y": top + (y1 + y2 + 1) // 2, "w": x2 - x1, "h": y2 + 1 - y1,
                          "pixels": sum(end - start for _, start, end in part)})
        return sorted(found, key=lambda blob: -blob["pixels"])

    @x11.alone()
    def click(self, at: Place, button: str = "left", count: int = 1) -> None:
        x, y = spot(at)
        number = {"left": 1, "middle": 2, "right": 3}[button]
        self._log(f"click {round(x)},{round(y)}")
        x11.motion(x, y)
        for _ in range(count):
            x11.button(number, 1)
            time.sleep(x11.GAP)
            x11.button(number, 0)
            time.sleep(x11.GAP)
        x11.arrived()

    @x11.alone()
    def move(self, at: Place) -> None:
        x, y = spot(at)
        self._log(f"move {round(x)},{round(y)}")
        x11.motion(x, y)

    @x11.alone()
    def scroll(self, at: Place, steps: int) -> None:
        x, y = spot(at)
        self._log(f"scroll {round(x)},{round(y)} by {steps}")
        x11.motion(x, y)
        for _ in range(abs(steps)):
            x11.button(5 if steps > 0 else 4, 1)
            x11.button(5 if steps > 0 else 4, 0)
            time.sleep(x11.GAP)
        x11.arrived()

    @x11.alone()
    def drag(self, points: list[Place], seconds: float = 0.5) -> None:
        spots = [spot(point) for point in points]
        if len(spots) < 2:
            raise Problem("A drag needs at least two points")
        self._log(f"drag through {len(spots)} points from {spots[0]} to {spots[-1]}")
        x11.drag(spots, seconds)

    @x11.alone()
    def key(self, *keys: str) -> None:
        self._log(f"key {' '.join(keys)}")
        x11.press(list(keys), 0)

    @x11.alone()
    def key_down(self, key: str) -> None:
        self._log(f"key_down {key}")
        self._held[key] = x11.combination_codes(key)
        x11.send(self._held[key], 1)

    @x11.alone()
    def key_up(self, key: str) -> None:
        self._log(f"key_up {key}")
        x11.send(self._held.pop(key, []) or x11.combination_codes(key), 0)

    @x11.alone()
    def type(self, text: str) -> None:
        if not isinstance(text, str):
            raise Problem(f"{TYPES}. This value is of the kind {type(text).__name__}, so nothing was typed. To see "
                          "what a value is, print it. To type a number, use type(str(number))")
        self._log(f"type {text[:40]!r}")
        self._enter(text)

    def _enter(self, text: str) -> None:
        # Cua Driver changes the keyboard for letters without a key, and back afterwards. While Chromium reads a changed
        # keyboard, it handles keys before a click that was sent ahead of them, and the text lands in another field.
        pause = 0.0 if all(x11.has_key(character) for character in text) else CHANGED
        time.sleep(pause)
        act.write(text)
        time.sleep(pause)

    def _field(self, x: float, y: float) -> dict[str, Any] | None:
        """What has the keyboard after a click there, or None if the front app does not describe itself."""
        if not (window := driver.windows()[:1]):
            return {"role": "", "field": False}
        at = [round(n) for n in (window[0]["pid"], x, y, window[0]["x"], window[0]["y"])]
        found: dict[str, Any] | None = controls.accessible("field", *at)
        return found

    @x11.alone()
    def fill_field(self, at: Place, text: str) -> bool:
        if "\t" in text:
            raise Problem("Nothing was typed, because a tab moves the keyboard to the next field. Fill each field by "
                          "itself. In a text area where a tab is a character, use click, key and type")
        text = text.replace("\r\n", "\n")  # as act.write types it
        x, y = spot(at)
        self.click(at)
        deadline = time.monotonic() + ANSWER_SECONDS
        if (field := self._field(x, y)) and not field["role"]:
            controls.look(0)  # Chromium describes its pages only after somebody has read them
        while (field := self._field(x, y)) and not field["field"]:
            if time.monotonic() > deadline:
                has = f"the {field['role']} {shorten(field['name'], LINE)!r}" if field["role"] else "nothing"
                raise Problem(f"Nothing was typed. After a click at {x:g},{y:g} the keyboard should be in a text field "
                              f"at that point, but {has} has it. Give a point in the field itself. If the app draws "
                              "the field without describing it, use click, key and type")
            time.sleep(0.05)
        if "\n" in text and not (field and field["lines"]):
            raise Problem(f"Nothing was typed, because the field at {x:g},{y:g} is not known to take several lines, "
                          "and Return can send off a form. Fill it with one line, or use click, key and type")
        self.key("ctrl+a")
        hidden = bool(field and field["hidden"])
        if hidden or not text:
            self.key("Delete")
        if hidden and text:  # of a password only the length can be checked, and the old one can have the same
            self._holds(x, y, "")
        if text:
            self._log(f"type {len(text)} characters")
            self._enter(text)
        if field and self._holds(x, y, text):
            return True
        self._unread.append(f"{x:g},{y:g} (line {self._line()})")
        return False

    def _holds(self, x: float, y: float, text: str) -> bool:
        """Whether the field there has taken over this text. False if the app does not say what the field holds."""
        deadline = time.monotonic() + ANSWER_SECONDS
        while True:
            field = self._field(x, y) or {"field": False}
            if not field["field"]:
                holds = "lost the keyboard, so its value cannot be read"
            elif field["hidden"]:
                holds = f"holds {field['length']} characters instead of {len(text)}" * (field["length"] != len(text))
            elif field["text"] is None:
                return False
            else:
                same = field["text"] in (text, text + "\n")  # Chromium adds a line break to some texts, also to none
                holds = "" if same else f"holds {shorten(field['text'], LINE)!r} instead of the text"
            if not holds:
                return True
            if time.monotonic() > deadline:
                raise Problem(f"The field at {x:g},{y:g} {holds}")
            time.sleep(0.05)
