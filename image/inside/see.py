"""The tool that reads the screen."""
import re
import time

import controls
import driver
import pictures
import still as stillness
import x11
from answer import Answer, Problem

CANVAS_CHARS = 200  # of a canvas's text: a line or two. The end, because Chromium adds new text there


def brief(text: str) -> str:
    """Shortens the text of a canvas. Chromium lists all of it as one label without places, with old text in some."""
    canvas = re.fullmatch(r'(\s*canvas ")(.*)(".*)', text)
    if not canvas or len(canvas[2]) <= CANVAS_CHARS:
        return text
    return f"{canvas[1]}...{canvas[2][-CANVAS_CHARS:]}{canvas[3]}"


def see(find: str = "", wait: str = "", wait_seconds: int = -1, still: bool = False,
        quiet_ms: int = round(stillness.QUIET * 1000), window: int = 0, all: bool = False, save: bool = False,
        full: bool = False, client: str = "") -> Answer:
    told = ""
    if still:
        if wait:
            raise Problem("Use wait or still, not both.")
        told = stillness.wait(quiet_ms / 1000, stillness.SECONDS if wait_seconds < 0 else wait_seconds)["text"]
        wait_seconds = 0
    elif not wait:
        time.sleep(max(0, wait_seconds))
    elif wait_seconds < 0:  # 0 looks once
        wait_seconds = 30
    deadline = time.monotonic() + wait_seconds
    while True:
        windows, chosen, found, note = controls.look(window)
        visible = [driver.describe(w) for w in windows] + [text for text, place in found if place]
        met = not wait or any(wait.lower() in text.lower() for text in visible)
        if met or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    screen = x11.screen()
    file = pictures.picture(screen) if save else b""
    part, shots = pictures.changes(client, screen, full)

    lines = [*([told] if told else []), "Windows, front first:",
             *(map(driver.describe, windows) if windows else ["(none)"])]
    if chosen:
        lines += [f"Controls of {chosen['title']!r}:", *([note] if note else [])]
        shown = [r for r in found if find.lower() in r[0].lower()] if find else [r for r in found if all or r[1]]
        lines += [f"{text if find else brief(text)}  {place or '(not in view)'}" for text, place in shown]
        if find and found and not shown:
            lines.append(f"(none of its {len(found)} controls contains {find!r})")
        elif len(shown) < len(found) and not find:
            lines.append(f"({len(found) - len(shown)} more not in view, such as closed menus: see all, or find)")
    if not met:
        lines.insert(0, f"{wait!r} did not appear within {wait_seconds} seconds. The screen now:")
    if part:
        lines.append(part)
    if not met:
        raise Problem("\n".join(lines), shots, file)
    return Answer("\n".join(lines), shots, file)
