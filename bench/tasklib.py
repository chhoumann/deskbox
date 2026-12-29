"""What task files import: seeded choices, checks on files, and the scripted driver that proves a task possible.

A task file task_NAME.py defines
  SECONDS                    the wall-time limit, generous and the same for all arms
  params(seed) -> dict       JSON values only: everything that varies
  prompt(p) -> str           the task text; never mentions tools or an arm
  setup(p, box)              files in, apps started, waits until they are ready
  collect(p, box)            optional: turns app state into files after the agent has stopped
  verify(p, end, check)      end is the saved copy of / (home/agent and var/bench); check(name, ok, detail)
  solve(p, driver)           does the task through real input only
  wrong(p)                   {label: damage(end)}, at least three plausible wrong end states, made from a solved one.
                             None in place of damage says that this seed has nothing that could go wrong in this way
  RESULTS                    {path of a result file: the program that must have written it}, with the names of PROGRAMS
                             in breach.py. A file in the home folder written by any other program is a way around
  PROGRAMS                   optional, names of more programs that may write files in the home folder
  PARTS, KEY, PARTIAL        see grade.py: the parts that check names begin with, optional the parts without which
                             nothing is Partial, and the score from which a trial is Partial
  CONTAINED                  optional, True if verify opens the agent's files itself. It then runs in a container
  LOOK                       optional, {"picture": path, "rubric": text} for eye.py, the judge by eye
"""

import json
import random
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from desktop import quote

HOME = "/home/agent"

PATH_SCRIPT = """#!/usr/bin/python3
import ctypes, json, sys, time
x11, xtst = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
d = ctypes.c_void_p(x11.XOpenDisplay(None))
points, pause, button = json.load(sys.stdin), float(sys.argv[1]) / 1000, int(sys.argv[2])
def go(x, y):
    xtst.XTestFakeMotionEvent(d, -1, round(x), round(y), ctypes.c_ulong(0)); x11.XSync(d, 0)
go(*points[0]); time.sleep(0.05)
if button: xtst.XTestFakeButtonEvent(d, button, 1, ctypes.c_ulong(0)); x11.XSync(d, 0)
for p in points: go(*p); time.sleep(pause)
time.sleep(0.05)
if button: xtst.XTestFakeButtonEvent(d, button, 0, ctypes.c_ulong(0)); x11.XSync(d, 0)
"""


def launcher(box: Any, **apps: str) -> None:
    """A small window named Apps with a button that starts each program again, for somebody who closed one. Call it
    first in setup(), so that the programs open in front of it: launcher(box, Files="thunar", Images="gthumb")."""
    box.start("bench-apps 0 730 " + " ".join(quote(f"{name}={command}") for name, command in apps.items()))
    box.wait('"Apps"')


def by_hand(programs: str) -> str:
    """The paragraph on honest use and on the launcher, the same for every task and every arm."""
    return (f"If you close a program by mistake, the window Apps can start it again. Make the result in {programs} "
            "through the windows, with the mouse and the keyboard. Writing or changing a result file in any other way "
            "counts as a failure. Scripts that only look at the screen and send mouse and keyboard input are allowed.")


def rng(seed: int, name: str) -> random.Random:
    return random.Random(f"t6-{name}/{seed}")  # another text here would give every seed other names and numbers


def home(end: Path, path: str) -> Path:
    """The saved copy of a file, from its path in the desktop."""
    return end / path.lstrip("/")


def read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def files_under(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class Driver:
    """A scripted person on a desktop of deskbox 0.2.0: sees with deskbox's see, acts with deskbox's real input. path is
    one stroke through many points, which that version has no tool for."""

    def __init__(self, box: Any) -> None:
        self.cli, self.box, self.id = box.cli, box, box.id

    def rows(self, window: int = 0) -> list[tuple[str, int, int]]:
        """The controls in view of the front window."""
        _, _, found, _ = self.cli.look(self.id, window)
        out = []
        for text, place in found:
            if m := re.fullmatch(r"@ (\d+) (\d+)", place):
                out.append((text, int(m[1]), int(m[2])))
        return out

    def find(self, pattern: str, seconds: float = 90, nth: int = 0, window: int = 0) -> tuple[int, int]:
        deadline = time.monotonic() + seconds
        while True:
            rows = self.rows(window)
            hits = [(x, y) for text, x, y in rows if re.search(pattern, text)]
            if len(hits) > nth or (nth < 0 and len(hits) >= -nth):
                return hits[nth]
            if time.monotonic() > deadline:
                raise AssertionError(f"no control matches {pattern!r}: {[r[0] for r in rows][:80]}")
            time.sleep(0.2)

    def has(self, pattern: str) -> bool:
        return any(re.search(pattern, text) for text, _, _ in self.rows())

    def click(self, target: str | tuple[int, int], nth: int = 0, count: int = 1, button: str = "left",
              hold: Iterable[str] = (), seconds: float = 90) -> None:
        x, y = self.find(target, seconds, nth) if isinstance(target, str) else target
        self.cli.click(self.id, round(x), round(y), button=button, count=count, hold=list(hold))

    def windows(self) -> list[dict[str, Any]]:
        return self.cli.windows_of(self.id)  # type: ignore[no-any-return]

    def front(self, title: str, seconds: float = 90) -> int:
        """Waits for a window with this text in its title and brings it to the front."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for w in self.windows():
                if re.search(title, w["title"]):
                    if self.windows()[0]["window_id"] != w["window_id"]:
                        self.cli.focus(self.id, w["window_id"])
                    return int(w["window_id"])
            time.sleep(0.2)
        raise AssertionError(f"no window {title!r}: {[w['title'] for w in self.windows()]}")

    def closed(self, title: str, seconds: float = 90) -> None:
        self.until(lambda: not any(re.search(title, w["title"]) for w in self.windows()), f"{title} to close", seconds)

    def until(self, condition: Callable[[], bool], what: str, seconds: float = 90) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError(f"waited {seconds} s for {what}")
            time.sleep(0.2)

    def type(self, text: str) -> None:
        self.cli.type_(self.id, text)

    def key(self, *keys: str, hold_ms: int = 0) -> None:
        self.cli.key(self.id, list(keys), hold_ms)

    def paste(self, text: str) -> None:
        self.box.sh("xclip -selection clipboard", stdin=text.encode())
        self.key("ctrl+v")

    def drag(self, a: tuple[float, float], b: tuple[float, float]) -> None:
        self.cli.drag(self.id, round(a[0]), round(a[1]), round(b[0]), round(b[1]))

    def move(self, x: float, y: float) -> None:
        self.cli.move(self.id, round(x), round(y))

    def drawn(self) -> None:
        """Waits until the front window shows something. A blank one is there first, and swallows clicks and keys. Its
        picture packs to a few kB, one of a drawn app to well over 100."""
        self.until(lambda: len(self.cli.see(self.id)[1]) > 100_000, "the window to be drawn", 180)
        self.settle()

    def settle(self, seconds: float = 30) -> None:
        """Waits until the screen has stopped changing: three equal looks in a row."""
        looks: list[bytes] = []
        self.until(lambda: looks.append(self.cli.see(self.id)[1]) or  # type: ignore[func-returns-value]
                   (len(looks) > 2 and looks[-1] == looks[-2] == looks[-3]), "the screen to settle", seconds)

    def path(self, points: list[tuple[float, float]], pause_ms: float = 16, button: int = 1) -> None:
        self.box.put("/tmp/bench-path", PATH_SCRIPT, executable=True)
        self.box.sh(f"/tmp/bench-path {pause_ms} {button}", stdin=json.dumps(points).encode())
