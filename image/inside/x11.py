"""The screen, the mouse and the keyboard, straight from the X server."""
import contextlib
import ctypes
import fcntl
import math
import mmap
import os
import sys
import time
from collections.abc import Iterable, Iterator

from answer import Problem

WIDTH, HEIGHT = 1280, 800  # fixed in ../desktop; small enough that models see it unscaled
COLORS, Z_PIXMAP = ctypes.c_ulong(0xFFFFFF), 2
KEYS, BUTTONS = range(8, 256), range(1, 6)
BUTTON_NAMES = {"left": 1, "middle": 2, "right": 3}
X_NAMES = """Return Tab Escape BackSpace Delete Insert Home End Page_Up Page_Down Up Down Left Right Caps_Lock Num_Lock
    F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 F11 F12"""
NAMES = {name.lower(): name for name in X_NAMES.split()} | {
    "enter": "Return", "esc": "Escape", "del": "Delete", "ins": "Insert", "pageup": "Page_Up", "pgup": "Page_Up",
    "pagedown": "Page_Down", "pgdn": "Page_Down", "capslock": "Caps_Lock", "numlock": "Num_Lock", "ctrl": "Control_L",
    "control": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "option": "Alt_L", "super": "Super_L",
    "meta": "Super_L", "win": "Super_L", "cmd": "Super_L", "command": "Super_L", "dash": "minus", "equals": "equal",
    "star": "asterisk", "dot": "period"}
FRAME = 1 / 60  # seconds, of the 60 Hz screen
GAP = 0.01  # apps such as Blender take a release and a press in the same moment for one held key
BEFORE = "/dev/shm/before-input"  # the screen just before the last step of input
# Seconds. Inputs that follow each other faster are one step, such as a click with a key held down. A choice: those of
# one line of a script came 0.01 apart, and most apps show an answer after 0.05.
STEP = 0.1
# Seconds for a click to reach the app. Openbox passes one on in milliseconds, so one that takes this long hangs.
ARRIVE_SECONDS = 10.0
TURN = "/dev/shm/turn"  # locked by the call that sends input
HELD = 256  # where the second half of the board starts

Point = tuple[float, float]

x11: ctypes.CDLL
xtst: ctypes.CDLL
xss: ctypes.CDLL
display: ctypes.c_void_p
root: ctypes.c_ulong
turn: int
# One byte for each code of a key or a mouse button, twice. First whether it was down when this call got its turn, and
# then whether this call holds it down between its inputs. No code is 0, and that byte tells whether it is its turn.
board: mmap.mmap


class Image(ctypes.Structure):  # the start of an XImage
    _fields_ = [("before", ctypes.c_int * 4), ("data", ctypes.c_void_p)]


class Saver(ctypes.Structure):  # an XScreenSaverInfo
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("events", ctypes.c_ulong)]


def connect() -> None:
    """Every process needs a connection of its own."""
    global x11, xtst, xss, display, root
    x11, xtst, xss = (ctypes.CDLL(name) for name in ("libX11.so.6", "libXtst.so.6", "libXss.so.1"))
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XGetImage.restype = ctypes.POINTER(Image)
    x11.XDefaultRootWindow.restype = x11.XStringToKeysym.restype = x11.XkbKeycodeToKeysym.restype = ctypes.c_ulong
    display = ctypes.c_void_p(x11.XOpenDisplay(None))
    if not display:
        sys.exit("The screen of this desktop has crashed. /tmp/xvfb.log can say why. Start a new one with: deskbox up")
    root = ctypes.c_ulong(x11.XDefaultRootWindow(display))


# ------------------------------------------------------------------ the screen


def on_screen(*points: Point) -> None:
    for x, y in points:
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise Problem(f"{x},{y} is outside the {WIDTH}x{HEIGHT} screen. Nothing was sent.")


def area(x: int, y: int, width: int, height: int) -> bytes:
    """Part of the screen: for each pixel blue, green, red and a zero."""
    image = x11.XGetImage(display, root, x, y, width, height, COLORS, Z_PIXMAP)
    pixels = ctypes.string_at(image.contents.data, width * height * 4)
    x11.XDestroyImage(image)
    return pixels


def screen() -> bytes:
    return area(0, 0, WIDTH, HEIGHT)


def remember() -> None:
    """Comes before every input. Keeps the screen as it is then, so that a later look can tell whether the input changed
    anything."""
    if idle() >= STEP or not os.path.exists(BEFORE):
        with open(f"{BEFORE}-{os.getpid()}", "wb") as file:
            file.write(screen())
        os.replace(file.name, BEFORE)


def before_input() -> bytes | None:
    """The screen that remember kept, or None if there was no input yet."""
    if os.path.exists(BEFORE):
        with open(BEFORE, "rb") as file:
            return file.read()
    return None


# ------------------------------------------------------------------ the state of mouse and keyboard


def idle() -> float:
    """Seconds since the last input of anyone."""
    info = Saver()
    xss.XScreenSaverQueryInfo(display, root, ctypes.byref(info))
    return float(info.idle / 1000)


def query_pointer() -> tuple[int, int, int]:
    x, y, state, unused = ctypes.c_int(), ctypes.c_int(), ctypes.c_uint(), ctypes.c_ulong()
    x11.XQueryPointer(display, root, *[ctypes.byref(unused)] * 2, ctypes.byref(x), ctypes.byref(y),
                      *[ctypes.byref(unused)] * 2, ctypes.byref(state))
    return x.value, y.value, state.value


def pointer() -> tuple[int, int]:
    return query_pointer()[:2]


def down() -> set[int]:
    """The keys and the mouse buttons that are down. The codes of the two do not overlap."""
    keys, state = ctypes.create_string_buffer(32), query_pointer()[2]
    x11.XQueryKeymap(display, keys)
    return ({key for key in KEYS if keys.raw[key // 8] >> key % 8 & 1}
            | {button for button in BUTTONS if state >> 7 + button & 1})


# ------------------------------------------------------------------ input


def line_up() -> None:
    """Comes once in a call, before it splits into two processes. They share their turn and the board, so that one can
    clean up after the other was killed in the middle of an input."""
    global turn, board
    turn, board = os.open(TURN, os.O_CREAT | os.O_RDWR), mmap.mmap(-1, 2 * HELD)


@contextlib.contextmanager
def alone() -> Iterator[None]:
    """Comes around every whole input. That of other calls waits until it is over, so a click cannot send the rest of a
    text to another field, and a ctrl cannot turn it into shortcuts."""
    if board[0]:  # this is a part of a larger input, such as the click of fill_field
        yield
        return
    try:
        fcntl.flock(turn, fcntl.LOCK_EX)
        before = down()  # only now, because until then it can be what another input has down for a moment
        board[1:HELD] = bytes(code in before for code in range(1, HELD))
        board[0] = 1
        yield
    except BaseException:  # also when the time of a script is over
        clean_up()
        raise
    finally:
        board[0] = 0
        fcntl.flock(turn, fcntl.LOCK_UN)


def hold(codes: list[int]) -> None:
    """Presses keys that stay down when this input is over."""
    for code in codes:
        board[HELD + code] |= not board[code]  # what was down already belongs to another call
    send(codes, 1)


def let_go(codes: Iterable[int]) -> None:
    """Releases these keys and mouse buttons, which then no longer belong to this call."""
    for code in codes:
        if code in BUTTONS:
            button(code, 0)
        else:
            send([code], 0)
        board[HELD + code] = 0


def clean_up() -> None:
    """Releases all that this call still has down: what it holds, and what an input that did not come to its end has
    pressed. It takes no turn, so that a call which is over waits for no other."""
    pressed = {code for code in down() if not board[code]} if board[0] else set[int]()
    let_go(pressed.union(code for code in range(1, HELD) if board[HELD + code]))


def arrived(number: int) -> None:
    """Comes after every click or wheel turn with this mouse button. Openbox gets it before the app does, to give the
    window the keyboard. While it is busy, X shows the button as pressed, and sends keys to the window that had the
    keyboard before."""
    deadline = time.monotonic() + ARRIVE_SECONDS
    while query_pointer()[2] >> 7 + number & 1:
        if time.monotonic() > deadline:
            raise Problem(f"The mouse button was sent, but did not reach the app within {ARRIVE_SECONDS:g} seconds. "
                          "Look at the screen before you type.")
        time.sleep(0.001)


def keysym_of(name: str) -> int:
    if len(name) == 1:
        return ord(name) if ord(name) < 256 else 0x1000000 + ord(name)
    return int(x11.XStringToKeysym(NAMES.get(name.lower(), name).encode()))


def key_of(keysym: int) -> list[int]:
    """The key codes that produce this symbol, with Shift first if it needs that, or none."""
    code = x11.XKeysymToKeycode(display, ctypes.c_ulong(keysym)) if keysym else 0
    for shifted in (0, 1):
        if code and x11.XkbKeycodeToKeysym(display, code, 0, shifted) == keysym:
            return [*(key_of(keysym_of("shift")) if shifted else []), code]
    return []


def has_key(character: str) -> bool:
    return character in "\n\t" or bool(key_of(keysym_of(character)))


def codes_of(name: str) -> list[int]:
    if codes := key_of(keysym_of(name)):
        return codes
    raise Problem(f"Unknown key: {name}. Nothing was sent. Use names such as w, ?, space, Left or ctrl+a, or type for "
                  "text.")


def combination_codes(combination: str) -> list[int]:
    names = combination.replace("++", "+plus").split("+") if combination != "+" else ["plus"]
    if len(names) > 1:  # ctrl+A means ctrl+a: Shift is named when it is wanted
        names = [name.lower() if len(name) == 1 else name for name in names]
    return list(dict.fromkeys(code for name in names for code in codes_of(name)))


def send(codes: list[int], down: int) -> None:
    for code in codes:
        xtst.XTestFakeKeyEvent(display, code, down, ctypes.c_ulong(0))
    x11.XSync(display, 0)


def press(combinations: list[str], hold_ms: int) -> None:
    """Presses each key or combination, keeps it down that long and releases it."""
    for codes in [combination_codes(combination) for combination in combinations]:  # all are known before one is sent
        try:
            send(codes, 1)
            time.sleep(max(GAP, hold_ms / 1000))
        finally:
            send(codes[::-1], 0)
        time.sleep(GAP)


def motion(x: float, y: float) -> None:
    xtst.XTestFakeMotionEvent(display, -1, round(x), round(y), ctypes.c_ulong(0))
    x11.XSync(display, 0)


def button(number: int, down: int) -> None:
    xtst.XTestFakeButtonEvent(display, number, down, ctypes.c_ulong(0))
    x11.XSync(display, 0)


def drag(points: list[Point], seconds: float) -> None:
    """Drags with the left button through the points, in one stroke."""
    # The last pixels on the way take a frame each. Chromium drops something on a page only after three moves over the
    # target, and one that is small or reached fast would get fewer.
    (from_x, from_y), (x, y) = points[-2:]
    far = max(abs(x - from_x), abs(y - from_y)) or 1
    near, nearer = ((x - (x - from_x) * n / far, y - (y - from_y) * n / far) for n in (min(2, far), min(1, far)))
    points = [*points[:-1], near]
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    whole = sum(lengths) or 1
    motion(*points[0])
    button(1, 1)
    try:
        start, gone_by = time.monotonic() + GAP, 0.0
        for a, b, length in zip(points, points[1:], lengths):
            # One step for each frame, and always one on the point itself.
            steps = max(1, math.ceil(length / whole * seconds / FRAME))
            for step in range(1, steps + 1):
                share = (gone_by + length * step / steps) / whole
                time.sleep(max(0, start + share * seconds - time.monotonic()))
                motion(a[0] + (b[0] - a[0]) * step / steps, a[1] + (b[1] - a[1]) * step / steps)
            gone_by += length
        for point in (nearer, (x, y)):
            time.sleep(FRAME)
            motion(*point)
        time.sleep(FRAME)
    finally:
        button(1, 0)
    arrived(1)
