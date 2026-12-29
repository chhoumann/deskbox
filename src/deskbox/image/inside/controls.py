"""The controls of a window with the points to click, from the answers of Cua Driver."""
import functools
import json
import re
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple

import driver
from answer import Problem
from x11 import HEIGHT, WIDTH

READ_MS = 10_000  # the driver's own limit of 1 s cuts large apps short on a busy host; only a hung app gets here
SCREEN = {"x": 0, "y": 0, "width": WIDTH, "height": HEIGHT}
COVERED = "(covered by another window)"


def within(box: dict[str, Any], x: int, y: int) -> bool:
    return bool(box["x"] <= x < box["x"] + box["width"] and box["y"] <= y < box["y"] + box["height"])


class Row(NamedTuple):
    """A control, or a plain text without an index."""
    depth: int
    number: int | None  # the driver's index
    role: str
    name: str
    about: str
    value: str | None
    state: str  # such as " checked=true"
    frame: dict[str, Any] | None
    entry: bool = False  # of a menu or list that opens as a popup


def clean(text: str) -> str:
    """The text of an app on one line, without the characters that stand for embedded objects."""
    return " ".join(re.sub("[\ufffc\u200b]", "", text).splitlines())


def in_order(state: dict[str, Any]) -> list[Row]:
    """All rows of the driver's answer. It lists controls and plain texts apart, and only its markdown tells how they
    follow each other. That has the texts of apps as they are, so they can look like rows. Rows therefore come from the
    lists alone, and the markdown is only searched for the next row of each, behind the texts of the row before."""
    markdown = state.get("tree_markdown", "")
    controls = sorted(state["elements"], key=lambda e: -e["element_index"])  # the next one is the last
    texts = state.get("observations", [])[::-1]
    out: list[Row] = []
    at = 0

    def passed(text: str) -> bool:
        nonlocal at
        if markdown.startswith(text, at):
            at += len(text)
            return True
        return False

    while at < len(markdown):
        if texts and passed("  " * texts[-1]["depth"] + '- {role} = "{label}"\n'.format(**texts[-1])):
            row = texts.pop()
            out.append(Row(row["depth"], None, row["role"], clean(row["label"]), "", None, "", row.get("frame")))
        elif controls and passed("  " * controls[-1]["depth"] + '- [{element_index}] {role} "'.format(**controls[-1])):
            row = controls.pop()
            name, about, value = row.get("label", ""), row.get("description", ""), row.get("value")
            if not passed(name + '"'):  # the name is blank, and the list has the description in its place
                name, at = "", markdown.index('"', at) + 1
            # Behind the description, the list has notes of the driver, each after a semicolon.
            ends = (end for end in range(len(about), 0, -1) if about[end:end + 1] in ("", ";"))
            about = next((about[:end] for end in ends if passed(f' (description "{about[:end]}")')), "")
            if value:
                passed(f' value="{value}"')
            end = markdown.index("\n", at)
            notes = re.findall(r'(?: \([^"()]*\))*$', markdown[at:end])[0]  # such as " (closed menu, 3 items; ...)"
            at = end + 1
            shown = "".join(f" {key}={str(row[key]).lower()}" for key in ("checked", "expanded") if key in row)
            shown += " [enabled=false]" * (row.get("enabled") is False) + notes
            out.append(Row(row["depth"], row["element_index"], row["role"], clean(name), clean(about),
                           clean(value) if value else None, shown, row.get("frame")))
        else:  # a plain text behind the 500th, where that list ends
            at = markdown.find("\n", at) + 1 or len(markdown)
    return out


BORDER = 1, 20, 1, 5  # pixels that Openbox adds to a window on the left, above, on the right and below


def lies_on(frame: list[float], window: dict[str, Any]) -> bool:
    """Whether a window that an app describes is this one on the screen. Some apps count the border, and a maximised
    window has less of it."""
    left, top, right, bottom = BORDER
    if not (0 <= frame[2] - window["width"] <= left + right and 0 <= frame[3] - window["height"] <= top + bottom):
        return False
    # GTK 4 tells sizes only: all of its windows are at 0,0.
    return not any(frame[:2]) or 0 <= window["x"] - frame[0] <= left and 0 <= window["y"] - frame[1] <= top


def tree(state: dict[str, Any]) -> list[Row]:
    """The rows of one window or popup, without those of the app's other windows. look adds these windows to the
    driver's answer as others, what accessible says of the app as described, and the window with the keyboard."""
    bounds, title = state["window_bounds"], clean(state.get("window_title", ""))
    others, described = state.get("others", []), state.get("described", [])
    listed = in_order(state)
    elements = {e["element_index"]: e for e in state["elements"]}

    # The driver may answer with other windows of the same app: all of them, or only another one when this window
    # has no tree (Electron's native file dialogs). It does not say so. Their controls are behind this window, so leave
    # out rows that surely belong to another window, and no others: an app can have names that differ from its titles,
    # places in another scale, and the keyboard in a menu.
    def elsewhere(name: str, frame: list[float] | None, active: bool | None = None) -> bool:
        if name and name == title and all(clean(window["title"]) != title for window in others):
            return False
        here = bool(frame and lies_on(frame, bounds))
        there = [window["window_id"] for window in others if frame and lies_on(frame, window)]
        if here != bool(there):
            return not here
        if state.get("keyboard") == state["window_id"]:  # then it is another window that does not have it
            return active is False and any(active and lies_on(frame, bounds) for _, frame, active in described)
        return active is True and state.get("keyboard") in there

    def fits(frame: list[float] | None) -> bool:
        return bool(frame and abs(frame[2] - bounds["width"]) < 64 and abs(frame[3] - bounds["height"]) < 64)

    starts = [i for i, row in enumerate(listed) if row.depth == 0]
    nameless = [frame for name, frame, _ in described if not name]
    if not starts:  # the entries of a popup, or a window without a name, which the driver leaves out
        own = [] if nameless and all(elsewhere("", frame) for frame in nameless) else [listed]
    elif "popup" in state:  # the app's window once more
        own = []
    else:
        blocks = [(listed[a:b], [f[key] for key in "xywh"] if (f := listed[a].frame) else None)
                  for a, b in zip(starts, [*starts[1:], None])]
        kept = []
        for i, (block, frame) in enumerate(blocks):
            alike = [other[0].name == block[0].name and place == frame for other, place in blocks]
            active = [active for name, place, active in described if name == block[0].name and place == frame]
            if not elsewhere(block[0].name, frame, active[sum(alike[:i])] if len(active) == sum(alike) else None):
                kept.append((block, frame))
        if all(block[0].name for block, _ in blocks) and any(lies_on(frame, bounds) for frame in nameless):
            kept = blocks  # this window can be one without a row of its own, and its controls follow those of another
        own = [block for block, _ in kept if title and block[0].name == title] or [
            block for block, frame in kept if fits(frame)]

    def is_entry(index: int | None) -> bool:  # not by the depth: the driver leaves out containers without a name
        element = above = elements.get(index, {})
        while above := elements.get(above.get("parent_index"), {}):  # Chromium groups entries in panels
            if above["role"] in ("menu", "menu item", "combo box"):  # Qt menu bars have menu items only
                return bool(re.search("menu|item|cell", element["role"]))  # not the text of an editable combo box
        return False

    return [row._replace(entry="popup" in state or is_entry(row.number)) for block in own for row in block]


def center(row: Row) -> tuple[int, int] | None:
    frame = row.frame
    return (int(frame["x"] + frame["w"] / 2), int(frame["y"] + frame["h"] / 2)) if frame else None


def rows(state: dict[str, Any], above: list[dict[str, Any]], popups: list[dict[str, Any]] = []
         ) -> list[tuple[str, str]]:
    """The window's accessibility tree as (text, place). The place is the point to click, or empty when the
    control is not in view. above are the windows in front of this one, popups the bounds of its open menus."""
    out: list[tuple[str, str]] = []
    last: Row | None = None
    for row in tree(state):
        name, point = row.name.strip(), center(row)
        nameless = not (name or row.about or row.value)
        if nameless and re.match(r"(section|panel|filler|frame|unknown|group|static)\b", row.role):
            continue  # a layout box without a name
        if row.number is None and last:  # leave out the text in the row just printed, and beside a control its label
            if row.depth > last.depth and any(
                    said.strip().startswith(name) for said in (last.name, last.about, last.value or "")):
                continue
            if last.number is not None and last.name.strip() == name:
                continue
        last = row
        text = f'{row.role}{" =" if row.number is None else ""} "{row.name}"'
        if row.about:
            text += f' (description "{row.about}")'
        if row.value is not None:
            text += f' value="{row.value}"'
        text += row.state
        if row.value is None and re.match(r"(entry|text|combo box)\b", row.role):
            # Empty, or a dropdown of Chromium or Qt, or a web editor with a block for each line, listed below it.
            text += " (no value reported)"
        place = ""
        if point and within(SCREEN, *point):
            if any(within(popup, *point) for popup in popups):
                place = "@ {} {}".format(*point) if row.entry else "(covered by a popup)"
            elif within(state["window_bounds"], *point):
                place = COVERED if any(within(w, *point) for w in above) else "@ {} {}".format(*point)
        out.append((" " * row.depth + text, place))
    return out


def with_popups(state: dict[str, Any], read: Callable[..., dict[str, Any]]
                ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The answers that together list a window and its open menus, front first, and the bounds of these menus."""
    states = [state]

    def has_entries(box: dict[str, Any]) -> bool:
        return any(row.entry and (at := center(row)) and within(box, *at) for part in states for row in tree(part))

    def in_view(box: dict[str, Any]) -> bool:  # apps keep some popups outside the screen
        right, bottom = box["x"] + box["width"], box["y"] + box["height"]
        return bool(box["x"] < WIDTH and box["y"] < HEIGHT and right > 0 and bottom > 0)

    def contents(answer: dict[str, Any]) -> list[Any]:
        return [(e["role"], e.get("label"), e.get("frame")) for e in answer["elements"]]

    popups = {p["window_id"]: p["bounds"] for p in state.get("popups", []) if in_view(p["bounds"])}
    for popup, box in popups.items():
        if not has_entries(box):  # the window itself lists the menus of its menu bar, and a menu its submenus
            with suppress(Problem):  # it has closed meanwhile
                answer = read(window_id=popup)
                if "window_bounds" in answer and answer["elements"] and contents(answer) != contents(state):
                    states.insert(0, answer)  # not the app's window once more, as for a popup without a tree
    # Without entries it is a tooltip, or a panel whose controls the window lists like its own.
    return states, [box for box in popups.values() if has_entries(box)]


def accessible(*arguments: str | int) -> Any:
    """What accessible.py prints. It is a program of its own, because its library remembers old answers of the apps."""
    program = Path(__file__).with_name("accessible.py")
    return json.loads(driver.output_of(sys.executable, "-sE", str(program), *map(str, arguments)))


def look(window: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None, list[tuple[str, str]], str]:
    """Reads the windows, the chosen one (the front one for 0), its rows, and what the reader must know about them."""
    while True:
        windows = driver.windows()
        chosen = next((w for w in windows if window in (0, w["window_id"])), None)
        if window and not chosen:
            raise Problem(f"No window {window}. Open: {'; '.join(map(driver.describe, windows)) or 'none'}")
        if not chosen:
            return windows, None, [], ""
        read = functools.partial(driver.call, "get_window_state", pid=chosen["pid"], full_output=True,
                                 include_screenshot=False, timeout_ms=READ_MS)
        try:
            state = read(window_id=chosen["window_id"])
        except Problem as problem:
            return windows, chosen, [], f"Reading the controls failed, use the screenshot or try again: {problem}"
        if "window_bounds" not in state:
            continue  # it closed while the driver was reading it
        state["others"] = [w for w in windows if w["pid"] == chosen["pid"] and w is not chosen]
        answer = state["elements"] + state.get("observations", [])
        only = [row.get("label", "") for row in answer if row["depth"] == 0] == [state.get("window_title", "")]
        if state["others"] and answer and not only:  # rows that can be of another window
            # This comes first: when X says who has the keyboard, the app has been told and knows it when it answers.
            state["keyboard"] = driver.with_keyboard()
            state["described"] = [(clean(name), frame, active) for name, frame, active in accessible(chosen["pid"])]
            if not state["described"]:  # the app is busy, and without its answer nothing is evidence
                state["others"] = []
        above = [w for w in windows[:windows.index(chosen)] if w["is_on_screen"]]
        if not chosen["is_on_screen"]:
            found = [(text, "") for text, _ in rows(state, [])]
        elif any(w["pid"] == chosen["pid"] for w in above):
            found = rows(state, above)  # the driver names the popups of the whole app, and they are the front window's
        else:
            states, popups = with_popups(state, read)
            found = [row for part in states for row in rows(part, above, popups)]
        note = ""
        if state.get("truncation_reason") in ("node_budget", "huge_container"):
            note = "INCOMPLETE: part of this window has thousands of controls, which are left out. Work there by pixel."
        elif state.get("truncated") or state.get("web_content_pending") or not state.get("bounds_complete", True):
            note = "INCOMPLETE: the app did not answer in time, so controls or their positions are missing. Try again."
        elif state.get("observations_truncated"):
            note = "Only the first 500 plain texts of this window are listed, but all of its controls."
        elif not any(place for _, place in found) and not state["elements"]:
            note = "This app exposes no controls. Work from the screenshot."
        elif not found:
            note = "This window exposes no controls. Work from the screenshot."
        if not chosen["is_on_screen"] or any(place == COVERED for _, place in found):
            state_word = "partly or fully covered" if chosen["is_on_screen"] else "minimised"
            note += f" This window is {state_word}. Before you click in it, run focus with {chosen['window_id']}."
        return windows, chosen, found, note.strip()
