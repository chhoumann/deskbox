"""What a process describes to assistive programs.
accessible.py PID: its windows on the screen, in the order of Cua Driver.
    Prints [[name, [x, y, width, height], whether it has the keyboard], ...]
accessible.py field PID X Y LEFT TOP: what has the keyboard after a click at X,Y in its window, which is at LEFT,TOP.
    Prints {"role", "name", "field": whether it is a text field at that point}, with an empty role if nothing has it,
    and for a field "lines": whether it takes several, "hidden": whether it is for passwords, "length" and "text". The
    text is null for a password and in a web editor with a block for each line.
    Prints null if the process does not describe itself at all."""
import ctypes
import json
import sys
from collections.abc import Iterator

SCREEN, WINDOW = 0, 1  # what coordinates refer to
ACTIVE, EDITABLE, FOCUSED, MULTI_LINE, SHOWING, MANAGES_DESCENDANTS = 1, 7, 12, 17, 25, 31  # states


Item = ctypes.c_void_p  # an accessible object: an application, a window or a part of one


class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("x", "y", "width", "height")]


atspi = ctypes.CDLL("libatspi.so.0")
for name, result in (("atspi_get_desktop", ctypes.c_void_p), ("atspi_accessible_get_child_at_index", ctypes.c_void_p),
                     ("atspi_accessible_get_name", ctypes.c_char_p),
                     ("atspi_accessible_get_role_name", ctypes.c_char_p),
                     ("atspi_accessible_get_state_set", ctypes.c_void_p),
                     ("atspi_accessible_get_text_iface", ctypes.c_void_p),
                     ("atspi_text_get_text", ctypes.c_char_p),
                     ("atspi_component_get_extents", ctypes.POINTER(Rect))):
    getattr(atspi, name).restype = result


def children(of: Item) -> list[Item]:
    found = (atspi.atspi_accessible_get_child_at_index(of, i, None)
             for i in range(atspi.atspi_accessible_get_child_count(of, None)))
    return [Item(child) for child in found if child]  # one can close meanwhile


def has(item: Item, *states: int) -> list[bool]:
    held = ctypes.c_void_p(atspi.atspi_accessible_get_state_set(item))
    return [bool(atspi.atspi_state_set_contains(held, state)) for state in states]


def place(item: Item, kind: int) -> list[int]:
    rect = atspi.atspi_component_get_extents(item, kind, None)
    return [getattr(rect[0], name) for name, _ in Rect._fields_] if rect else []


def said(text: bytes | None) -> str:
    return (text or b"").decode(errors="replace")


def windows(apps: list[Item]) -> list[tuple[str, list[int], bool]]:
    out = []
    for window in (window for app in apps for window in children(app)):
        frame, (active, showing) = place(window, SCREEN), has(window, ACTIVE, SHOWING)
        if frame and showing:  # not a menu that was open before
            out.append((said(atspi.atspi_accessible_get_name(window, None)), frame, active))
    return out


def with_keyboard(item: Item, at: tuple[int, int] | None) -> Iterator[Item]:
    """The parts of a window that say that they have the keyboard, inner ones last. With a point, only those in parts
    that lie there, which leaves out the thousands of rows of a long page."""
    if at and at_point(item, SCREEN, *at) is False:
        return
    focused, endless = has(item, FOCUSED, MANAGES_DESCENDANTS)
    if focused:
        yield item
    if not endless:  # a spreadsheet has millions of cells and says so
        for child in children(item):
            yield from with_keyboard(child, at)


def at_point(item: Item, kind: int, x: int, y: int) -> bool | None:
    """None if the item does not say where it is on the screen, as in GTK 4, or has no size of its own."""
    left, top, width, height = place(item, kind) or [0] * 4
    if kind == SCREEN and not (left or top) or not (width and height):
        return None
    return left <= x < left + width and top <= y < top + height


def field(apps: list[Item], x: int, y: int, left: int, top: int) -> dict[str, object] | None:
    if not apps:
        return None
    found: dict[str, object] = {"role": "", "name": "", "field": False}
    # A window behind goes on saying that a part of it has the keyboard. GTK 4 says of no dialog that it is active.
    windows = [window for app in apps for window in children(app)]
    active = [window for window in windows if has(window, ACTIVE)[0]] or [
        window for window in windows
        if said(atspi.atspi_accessible_get_role_name(window, None)) in ("dialog", "alert")]
    # First where the point is, and then everywhere, because a part can reach out of the one that it is in.
    for item in (item for at in ((x, y), None) for window in active for item in with_keyboard(window, at)):
        role = said(atspi.atspi_accessible_get_role_name(item, None))
        editable, lines = has(item, EDITABLE, MULTI_LINE)
        here = at_point(item, SCREEN, x, y)
        if here is None:
            here = at_point(item, WINDOW, x - left, y - top)
        text = atspi.atspi_accessible_get_text_iface(item)
        found = {"role": role, "name": said(atspi.atspi_accessible_get_name(item, None)),
                 "field": bool(text and here) and (editable or role == "spin button")}  # Qt calls these not editable
        if found["field"]:
            length, hidden = atspi.atspi_text_get_character_count(ctypes.c_void_p(text), None), "password" in role
            holds = "" if hidden else said(atspi.atspi_text_get_text(ctypes.c_void_p(text), 0, length, None))
            tells = not hidden and "\ufffc" not in holds  # which stands for a block
            return {**found, "lines": lines, "hidden": hidden, "length": length, "text": holds if tells else None}
    return found


atspi.atspi_init()
# For one answer 800 ms, as is usual. The library would give an app that started lately 15 seconds, and that is for one
# that is not ready yet: this one has just answered Cua Driver, unless it hangs.
atspi.atspi_set_timeout(800, 0)
wanted = sys.argv[2 if sys.argv[1] == "field" else 1]
apps = [app for app in children(Item(atspi.atspi_get_desktop(0)))
        if atspi.atspi_accessible_get_process_id(app, None) == int(wanted)]
print(json.dumps(field(apps, *map(int, sys.argv[3:])) if sys.argv[1] == "field" else windows(apps)))
