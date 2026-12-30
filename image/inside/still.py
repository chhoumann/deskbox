"""Waits until the screen has reacted to the last input and come to rest."""
import contextlib
import os
import time
from pathlib import Path

import x11
from answer import LONGEST, Problem
from pictures import TILE, centers, tiles
from x11 import HEIGHT, WIDTH

RECORDER = Path("/tmp/record.pid")  # the process that records the screen, if there is one
# When the screen counts as still. Measured in 164 answers to inputs, in 11 desktop apps, a browser, and pages with a
# text cursor, a clock and a spinner.
QUIET = 0.8  # seconds. While the apps were idle, the longest pause between two changes was 0.65
START = 2.0  # seconds for the first change after an input. The slowest took 0.65. 2 instead of 1 cost 0.1 on average
# Of a CPU, above which an app is at work. A cursor, a clock and a spinner together mostly took 0.03 to 0.07, and pages
# that draw themselves all the time at least 0.10. Over 0.5 seconds the two overlap.
WORKING, WORKING_SECONDS = 0.08, 0.8
WORKING_QUIET = 4.0  # seconds, while an app works. Blender paused for 3.2 while it started
ROW = 2  # squares of TILE pixels above and below the one with the pointer. A choice: 80 pixels hold a button or a row
SMALL = 24  # squares of TILE pixels, less than 1% of the screen. A cursor, a clock and a spinner together changed 13
SECONDS = 10  # at most. Everything but a render came to rest within 5


def wait(quiet: float, seconds: float) -> dict[str, str]:
    """The state in which the wait ended, and a text that says what it saw."""
    if not 0 < quiet <= seconds <= LONGEST:
        raise Problem(f"The quiet time must be more than 0 and at most the {seconds} seconds of the whole wait, "
                      f"and these at most {LONGEST}.")
    start = time.monotonic()
    input_at = start - x11.idle()
    before = x11.before_input()  # None if there was no input yet
    row = x11.pointer()[1] // TILE

    def answered(screen: bytes) -> bool:
        """Whether more has changed than a control under the pointer, which often lights up long before the app
        has done what it was told to. Buttons, fields and rows of lists are at most 2 * ROW + 1 squares high."""
        return before is None or sum(abs(y - row) > ROW for _, y in tiles(before, screen)) > SMALL

    # Everything is compared with the screen after the last large change, and not with the one just before. So a
    # cursor, a clock or a spinner stays one small difference, and slow progress adds up to a large one.
    rest = seen = x11.screen()
    since, small, most = start, set[tuple[int, int]](), 0
    spread = start  # when something small last took up more room than before: progress does so again and again
    began = answered(seen)
    work = [(start, worked())]
    while True:
        time.sleep(0.05)
        now, screen = time.monotonic(), x11.screen()
        if screen != seen:
            seen, moved = screen, tiles(rest, screen)
            if len(moved) > SMALL:
                rest, since, spread, small, most = screen, now, now, set(), 0
                began = began or answered(screen)
            else:
                # What blinks comes back to its place, so that counts on. What moves along leaves it for the next.
                small = moved | {(x, y) for x, y in small if not moved & {
                    (x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1)}}
                if len(small) > most:
                    most, spread = len(small), now
        work = [*(point for point in work if point[0] >= now - WORKING_SECONDS), (now, worked())]
        busy = (work[-1][1] - work[0][1]) / (now - work[0][0]) >= WORKING if len(work) > 1 else True
        calm = now - since
        if now - spread >= quiet and (began or now - input_at >= START) and not busy:
            state = "settled" if began else "unchanged"
        elif calm >= max(quiet, WORKING_QUIET) and busy:
            state = "busy"
        elif now - start >= seconds:
            state = "timeout"
        else:
            continue
        break
    changed = tiles(before, seen) if before else set()
    only = f"only something small or under the pointer, at {centers(changed)}," if changed else "nothing"
    but = f"apart from something small at {centers(small)}, " if small else ""
    text = {"settled": f"Settled: {but}the screen has been still for {calm:.1f} s and the apps are idle.",
            "unchanged": f"Unchanged: {only} has changed since your last input, {now - input_at:.1f} s ago.",
            "busy": f"Busy: {but}the screen has been still for {calm:.1f} s, but an app is at work.",
            "timeout": f"Timeout: not settled after {seconds:g} s. The last change was {calm:.1f} s ago."}[state]
    if began and before:
        share = round(100 * len(changed) * TILE * TILE / (WIDTH * HEIGHT))
        text += f" {f'{share}%' if share else 'Under 1%'} of it differs from before your last input"
        text += f", the last change {since - input_at:.1f} s after it." if since > start else "."
    elif before and state != "unchanged":
        text += f" So far {only} has changed since your last input."
    if small and state in ("settled", "timeout"):
        text += f" What moves at {centers(small)} can be a cursor, a clock, or progress that goes on."
    return {"state": state, "text": text}


def worked() -> float:
    """The CPU seconds that the programs in the desktop have used so far, with those that they started and that ended.
    Without this process and what draws, records and shows the screen."""
    ours = {str(os.getpid()), RECORDER.read_text() if RECORDER.exists() else ""}
    ticks = 0
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):  # it has ended
            name, _, numbers = stat.read_text(errors="replace").partition("(")[2].rpartition(") ")
            if stat.parent.name not in ours and name not in ("Xvfb", "x11vnc"):
                ticks += sum(map(int, numbers.split()[11:15]))
    return ticks / os.sysconf("SC_CLK_TCK")
