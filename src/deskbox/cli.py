#!/usr/bin/env python3
"""Private Linux desktops for testing GUI apps. Each one is a Docker container with its own screen,
mouse, keyboard, clipboard and files. Nothing appears on the host.

  id=$(deskbox up --mount ~/app/dist)       start a desktop; --mount makes a host path visible inside
  deskbox launch $id ~/app/dist/My.AppImage start an app and wait for its window
  deskbox see $id --save shot.png           windows, controls with their x,y, and a screenshot
  deskbox click $id 640 400                 then: type, key, scroll, drag, move, focus
  deskbox down $id                          remove the desktop and everything in it

`up` desktops remove themselves after 30 minutes without a deskbox command. `deskbox mcp` serves the
same commands as MCP tools over stdio; its desktops end the moment the client goes away.
Actions report that input was sent, not that the app reacted: check with `see`.
"""

import argparse
import ast
import asyncio
import base64
import contextlib
import functools
import importlib.machinery
import importlib.util
import inspect
import json
import math
import os
import pwd
import re
import secrets
import shlex
import signal
import socket
import struct
import subprocess
import symtable
import sys
import tempfile
import threading
import time
import traceback
import zlib
from pathlib import Path
from collections.abc import Callable
from typing import IO, Annotated, Any, Literal, NamedTuple, cast, get_args, get_origin

VERSION = "0.5.0"
IMAGES = (f"deskbox:{VERSION}", f"ghcr.io/chhoumann/deskbox:{VERSION}")  # built on this host, published
WIDTH, HEIGHT = 1280, 800  # fixed in image/desktop; small enough that models see it unscaled
# An agent can be silent for one long foreground command (10 minutes in Claude Code) plus its own
# thinking. An idle desktop costs little, a desktop lost in the middle of a task costs the task.
LEASE_SECONDS = 30 * 60
MEMORY = "4g"  # two to three times what Obsidian or Blender used in our tests
READ_MS = 10_000  # the driver's own limit of 1 s cuts large apps short on a busy host; only a hung app gets here
HOLD_MS = 10_000  # longer than any press-and-hold gesture, short enough that the next command is not left waiting
CLICKS, WHEEL_STEPS = 3, 50  # the most that Cua Driver sends in one call. It leaves out the rest without a word
# As long as the longest foreground command of Claude Code. It must stay below LEASE_SECONDS, which a running script
# does not renew.
SCRIPT_SECONDS = 10 * 60
# Characters of a script's output. Numbers take about a token for two characters, and Claude Code warns about a tool's
# output from 10,000 tokens on.
PRINTED = 20_000
LINE = 200  # enough to recognise a line of the script or an input
CHANGED = 0.25  # seconds. For an app to notice a changed keyboard. In tests 0.05 was sometimes too short and 0.1 never
LAUNCH_SECONDS = 60  # generous: an AppImage unpacks itself before it starts
VIEWER_LOST_SECONDS = 120  # how long the machine of a viewer may be silent, e.g. while it changes networks
PARTS = 3  # pictures of one screen at most, for example a control, what it changed and a status line
MARGIN = 28  # pixels around a change: models read pictures in squares of 28, and a changed digit alone says little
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
# Seconds for an app to put the keyboard in a field that was clicked, or to say what it holds. A choice, with room for
# busy ones: Inkscape took 0.12, and GTK 4 and Qt 0.03.
ANSWER_SECONDS = 2.0
STILL_SECONDS = 10  # at most. Everything but a render came to rest within 5
TILE = 16  # pixels, less than MARGIN: comparing finer would hardly make the pictures smaller
CPUS = "4"  # software rendering would otherwise take every core of a shared host


Point = tuple[int, int]


class Problem(Exception):
    """An error the caller can act on. Its text says what to do next."""

    def __init__(self, text: str, pictures: list[bytes] | None = None) -> None:
        super().__init__(text)
        self.pictures = pictures or []


# ------------------------------------------------------------------ containers

mcp_owned: dict[str, subprocess.Popen[bytes]] = {}  # desktops held by this MCP connection
HERE = ""  # as a desktop's id: the one this process runs in, once run_script has set in_desktop
in_desktop = False


def output_of(command: list[str], stdin: bytes) -> bytes:
    # Always give it a stdin of its own: ours carries the MCP client's next requests.
    done = subprocess.run(command, input=stdin, capture_output=True)
    if done.returncode:
        raise Problem((done.stderr + done.stdout).decode(errors="replace").strip() or f"{command[:2]} failed")
    return done.stdout


def docker(*args: str, stdin: bytes = b"") -> bytes:
    try:
        return output_of(["docker", *args], stdin)
    except FileNotFoundError:
        raise Problem("docker is not installed or not on PATH. deskbox runs each desktop as a container.") from None


def running() -> dict[str, str]:
    """The desktops on this host, each with the version of its image. Before 0.2.1 images did not name it."""
    lines = docker("ps", "--filter", "label=deskbox", "--format", '{{.Names}} {{.Label "deskbox.version"}}').decode()
    desktops = (line.partition(" ") for line in lines.splitlines())
    return {name.removeprefix("deskbox-"): version for name, _, version in desktops}


def gone(desktop: str) -> Problem:
    return Problem(f"No desktop {desktop!r}. It may have ended. Start one with: deskbox up")


def check_desktop(desktop: str) -> None:
    """After a failed command: raises what is wrong with the desktop itself, if anything. lifeline makes input fail in a
    desktop of another version."""
    desktops = running()
    if desktop not in desktops:
        raise gone(desktop)
    if desktops[desktop] != VERSION:
        raise Problem(f"Desktop {desktop} runs deskbox {desktops[desktop] or 'before 0.2.1'}, and this is {VERSION}. "
                      "Start a new one with: deskbox up")


def inside(desktop: str, *command: str, stdin: bytes = b"") -> bytes:
    """Runs a command in the desktop and renews its lease."""
    if in_desktop:
        return output_of(list(command), stdin)
    try:
        return docker("exec", "-i", f"deskbox-{desktop}", "sh", "-c", 'touch /tmp/lease; exec "$@"', "sh", *command,
                      stdin=stdin)
    except Problem:
        check_desktop(desktop)
        raise


def act(desktop: str, *command: str, stdin: bytes = b"") -> bytes:
    """Runs a command that sends input to the screen. It ends, and lets go of all keys and buttons, when the client
    cancels the call or when this process dies, however it dies: both close the pipe that lifeline watches."""
    if in_desktop:  # a script, which runs under lifeline itself
        return inside(desktop, *command, stdin=stdin)
    if cancellation.cancelled():  # between two parts of one call
        raise Problem("The call was cancelled. Nothing more was sent.")
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            ["docker", "exec", "-i", f"deskbox-{desktop}", "sh", "-c", 'touch /tmp/lease; exec "$@"', "sh", "lifeline",
             VERSION, *command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors) as child:
        pipe, output = cast(IO[bytes], child.stdin), cast(IO[bytes], child.stdout)
        with contextlib.suppress(BrokenPipeError):  # the desktop is gone, which the exit code says too
            pipe.write(json.dumps(stdin.decode()).encode() + b"\n")
            pipe.flush()
        cancellation.on_cancel(pipe.close)
        out = output.read()
        if child.wait():
            check_desktop(desktop)
            errors.seek(0)
            raise Problem((errors.read() + out).decode(errors="replace").strip() or f"{command[0]} failed")
    return out


def cua(desktop: str, tool: str, run: Callable[..., bytes] = inside, **args: Any) -> dict[str, Any]:
    """Calls one Cua Driver tool in the desktop."""
    try:
        out = run(desktop, "cua-driver", "call", tool, stdin=json.dumps(args).encode())
    except Problem as problem:
        try:
            raise Problem(json.loads(str(problem))["refusal"]["message"]) from None
        except (ValueError, KeyError):
            raise problem from None
    result: dict[str, Any] = json.loads(out)
    if result.get("effect") == "refused":
        raise Problem(result.get("summary") or json.dumps(result))
    return result


def send(desktop: str, tool: str, **args: Any) -> None:
    """Sends real pointer or keyboard input to the screen, as a person at the desktop would."""
    cua(desktop, tool, act, target={"kind": "desktop", "display_id": "primary"}, **args)


def on_screen(*points: Point) -> None:
    for x, y in points:
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise Problem(f"{x},{y} is outside the {WIDTH}x{HEIGHT} screen. Nothing was sent.")


def windows_of(desktop: str) -> list[dict[str, Any]]:
    """Open windows, front first."""
    return sorted(cua(desktop, "list_windows")["windows"], key=lambda w: -w["z_index"])


def describe(window: dict[str, Any]) -> str:
    text = "{window_id} {title!r} {width}x{height} at {x},{y}".format(**window)
    return text if window["is_on_screen"] else text + " (minimised)"


CANVAS_CHARS = 200  # of a canvas's text: a line or two. The end, because Chromium adds new text there


def brief(text: str) -> str:
    """Shortens the text of a canvas. Chromium lists all of it as one label without places, with old text in some."""
    canvas = re.fullmatch(r'(\s*canvas ")(.*)(".*)', text)
    if not canvas or len(canvas[2]) <= CANVAS_CHARS:
        return text
    return f"{canvas[1]}...{canvas[2][-CANVAS_CHARS:]}{canvas[3]}"


def output_file(save: str) -> Path:
    """Checks a destination on the host before any work is done for it."""
    path = Path(save).expanduser()
    if path.is_dir() or not path.parent.is_dir() or not os.access(path.parent, os.W_OK):
        raise Problem(f"Cannot write {save}: name a file in an existing folder that you can write to.")
    return path


def mount_option(item: str) -> str:
    path, access = (item[:-3], "") if item.endswith(":rw") else (item, ",readonly")
    try:
        shown = Path("/" + os.path.abspath(Path(path).expanduser()).lstrip("/"))  # abspath keeps a leading //
        real = shown.resolve()
    except (RuntimeError, ValueError):  # an unknown ~user, or a character no path can have
        raise Problem(f"--mount {path!r}: no such file or directory") from None
    if not path or not real.exists():  # an empty path would be the current folder
        raise Problem(f"--mount {path!r}: no such file or directory")
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()  # not $HOME, which the caller can change
    # /proc exposes the files and secrets of host processes, /run and /tmp the sockets of its services.
    system = any(real.is_relative_to(top) for top in ("/proc", "/sys", "/dev", "/run"))
    if system or real == Path("/tmp") or home.is_relative_to(real) or real.is_socket():
        raise Problem(f"--mount {path}: refused. It would expose the host itself: a home directory, a system "
                      "folder or a socket. Name the folder the app needs.")
    if str(shown) in ("/bin", "/etc", "/lib", "/lib64", "/opt", "/sbin", "/usr"):
        raise Problem(f"--mount {path}: refused. It would hide the desktop's own {shown}, which it needs to run. "
                      "Name the folder in it that the app needs.")
    # Docker reads this as one line of CSV.
    fields = ["type=bind", f"source={real}", f"target={shown}"]
    return ",".join('"' + field.replace('"', '""') + '"' for field in fields) + access


def default_image() -> str:
    """The image of this version: the one built on this host if there is one, otherwise the published one."""
    built, published = IMAGES
    for image in IMAGES:
        if docker("images", "-q", "--", image).strip():
            return image
    print(f"Downloading {published} (about 330 MB, once) ...", file=sys.stderr, flush=True)
    try:
        docker("pull", "--quiet", published)
    except Problem as problem:
        build = shlex.join(["docker", "build", "-t", built, str(Path(__file__).resolve().parent / "image")])
        raise Problem(f"Could not download {published}: {problem}\nBuild it on this host instead, which takes a few "
                      f"minutes: {build}") from None
    return published


# ------------------------------------------------------------------ commands
# Each function is one CLI command and one MCP tool. Its signature is the interface of both.


def up(
    mount: Annotated[list[str], "Host path to show inside at the same path, read-only. PATH:rw to allow writes"] = [],
    network: Annotated[bool, "Give the desktop internet access. Off by default"] = False,
    image: Annotated[str, "Local image built FROM the deskbox image, for apps that need extra packages"] = "",
) -> str:
    """Start a private desktop and print its id."""
    volumes = [option for item in mount for option in ("--mount", mount_option(item))]
    if not image:
        image = default_image()
    elif not docker("images", "-q", "--", image).strip():
        raise Problem(f"Image {image} is not on this host. Build or pull it first.")
    labels = json.loads(docker("image", "inspect", "--format", "{{json .Config.Labels}}", "--", image)) or {}
    if (version := labels.get("deskbox.version")) != VERSION:
        raise Problem(f"Image {image} was built from deskbox {version or 'before 0.2.1'}, and this is {VERSION}. "
                      f"Build it again FROM {IMAGES[1]}")
    desktop = secrets.token_hex(3)
    held = server_mode
    command = [
        "docker", "run", "--rm", "--init", "--name", f"deskbox-{desktop}", "--label", "deskbox",
        "--network", "bridge" if network else "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        # Shared memory counts towards --memory, so it needs no smaller limit of its own.
        "--memory", MEMORY, "--memory-swap", MEMORY, "--shm-size", MEMORY, "--cpus", CPUS,
        "--user", f"{os.getuid()}:{os.getgid()}", *volumes,
        *(["-i", image, "held"] if held else ["-d", image, "lease", str(LEASE_SECONDS)]),
    ]
    if held:
        # The container ends when its stdin closes. The kernel closes it when this process dies, however it dies.
        mcp_owned[desktop] = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.PIPE)
    else:
        docker(*command[1:])
    deadline = time.monotonic() + 30
    while True:
        try:
            docker("exec", f"deskbox-{desktop}", "test", "-f", "/tmp/ready")
            return desktop
        except Problem:
            if held and mcp_owned[desktop].poll() is not None:
                raise Problem(cast(IO[bytes], mcp_owned.pop(desktop).stderr).read().decode().strip()) from None
            if not held and desktop not in running():
                raise Problem(f"The desktop ended while starting. Was {image} built from this version of deskbox? "
                              "Does a --mount hide a folder it needs, such as /usr/bin?") from None
            if time.monotonic() > deadline:
                down(desktop)
                raise Problem("The desktop did not start within 30 seconds. Is the host overloaded?") from None
            time.sleep(0.05)


def launch(
    desktop: Annotated[str, "Desktop id from up"],
    command: Annotated[list[str], "Program and arguments, e.g. an AppImage in a mounted folder"],
) -> str:
    """Start an app and wait until it opens a window. The app keeps running afterwards. Close it and launch it
    again to restart it; its settings stay until the desktop ends."""
    before = {w["window_id"] for w in windows_of(desktop)}
    base = f"/tmp/app-{secrets.token_hex(3)}"
    inside(desktop, "sh", "-c",
           f'(setsid sh -c \'echo $$ >{base}.sid; "$@"; echo $? >{base}.exit\' sh "$@" >{base}.log 2>&1 </dev/null &)',
           "sh", *command)
    output = f"App output: {base}.log (read it with exec)"

    def elsewhere(state: str, hint: str, kind: str, windows: list[dict[str, Any]]) -> str:
        listed = "\n".join(map(describe, windows)) or "(none)"
        return f"The command {state} and opened no window of its own. {hint} {kind}:\n{listed}\n{output}"

    ended = 0.0
    new: list[dict[str, Any]] = []
    deadline = time.monotonic() + LAUNCH_SECONDS
    while time.monotonic() < deadline:
        new = [w for w in windows_of(desktop) if w["window_id"] not in before]
        # Windows of the processes this command started have its session id: field 6 of /proc/PID/stat.
        report = inside(desktop, "sh", "-c", f'''cat {base}.sid; echo "$(cat {base}.exit 2>/dev/null)"
            for pid in "$@"; do sed 's/.*) //' /proc/$pid/stat | cut -d ' ' -f 4; done 2>/dev/null; true''', "sh",
                        *(str(w["pid"]) for w in new)).decode().split("\n")
        session, code, owners = report[0], report[1], report[2:]
        if own := [w for w, owner in zip(new, owners) if owner == session]:
            return "\n".join([*(f"Opened {describe(w)}" for w in own), output])
        if code not in ("", "0"):
            tail = inside(desktop, "tail", "-n", "20", f"{base}.log").decode(errors="replace")
            raise Problem(f"{shlex.join(command)} exited with code {code} before opening a window:\n{tail}")
        if code == "0":  # handed over to another process, often the app that is already running
            ended = ended or time.monotonic()
            if new or time.monotonic() - ended > 5:
                return elsewhere("ended with code 0", "If the app was already open, it probably used that window.",
                                 *(("New windows", new) if new else ("Windows now", windows_of(desktop))))
        time.sleep(0.2)
    if new:  # a wrapper that started the app in a session of its own, or another app
        return elsewhere("is still running", "It may have started these through another process.", "New windows", new)
    tail = inside(desktop, "tail", "-n", "20", f"{base}.log").decode(errors="replace")
    raise Problem(f"The command is running but opened no window in {LAUNCH_SECONDS} seconds. "
                  f"Output so far ({base}.log):\n{tail}")


def exec_(
    desktop: Annotated[str, "Desktop id from up"],
    command: Annotated[list[str], "Command to run inside, e.g. cat FILE, or xclip -o -selection clipboard"],
) -> str:
    """Run a command inside the desktop to completion and return its output. Use launch for apps."""
    pid_file = f"/tmp/exec-{secrets.token_hex(3)}"
    child = subprocess.Popen(["docker", "exec", f"deskbox-{desktop}", "sh", "-c", 'echo $$ >"$0"; exec "$@"', pid_file,
                              *command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    stop = f"until [ -s {pid_file} ]; do sleep 0.05; done; kill -KILL -$(cat {pid_file})"
    cancellation.on_cancel(lambda: inside(desktop, "sh", "-c", stop))
    while True:
        inside(desktop, "true")  # a long command keeps the lease alive for as long as we are here to see it
        try:
            out = child.communicate(timeout=LEASE_SECONDS / 4)[0].decode(errors="replace").rstrip("\n")
            break
        except subprocess.TimeoutExpired:
            continue
    if child.returncode:
        raise Problem(f"{out}\n(exit code {child.returncode})".lstrip("\n"))
    return out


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


def center(row: Row) -> Point | None:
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
            with contextlib.suppress(Problem):  # it has closed meanwhile
                answer = read(window_id=popup)
                if "window_bounds" in answer and answer["elements"] and contents(answer) != contents(state):
                    states.insert(0, answer)  # not the app's window once more, as for a popup without a tree
    # Without entries it is a tooltip, or a panel whose controls the window lists like its own.
    return states, [box for box in popups.values() if has_entries(box)]


def look(desktop: str, window: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None, list[tuple[str, str]], str]:
    """Reads the windows, the chosen one (the front one for 0), its rows, and what the reader must know about them."""
    while True:
        windows = windows_of(desktop)
        chosen = next((w for w in windows if window in (0, w["window_id"])), None)
        if window and not chosen:
            raise Problem(f"No window {window}. Open: {'; '.join(map(describe, windows)) or 'none'}")
        if not chosen:
            return windows, None, [], ""
        read = functools.partial(cua, desktop, "get_window_state", pid=chosen["pid"], full_output=True,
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
            # xprop comes first: when X says who has the keyboard, the app has been told and knows it when it answers.
            keyboard, described = inside(desktop, "sh", "-c", 'xprop -root _NET_ACTIVE_WINDOW; accessible "$1"', "sh",
                                         str(chosen["pid"])).decode().splitlines()
            state["keyboard"] = int(keyboard.split()[-1], 0)  # 0x0 for none
            state["described"] = [(clean(name), frame, active) for name, frame, active in json.loads(described)]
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


last_screens: dict[str, bytes] = {}  # the pixels of the last screenshot that the MCP client got of each desktop


def screenshot(desktop: str) -> bytes:
    """The screen as rows of red, green and blue bytes."""
    return inside(desktop, "grab")


Box = tuple[int, int, int, int]  # left, top, right, bottom


def tiles(old: bytes, new: bytes, depth: int = 3) -> set[tuple[int, int]]:
    """The squares of TILE pixels that differ between two screens with this many bytes a pixel."""
    found, line, step = set[tuple[int, int]](), WIDTH * depth, TILE * depth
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


def area(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def picture(screen: bytes, left: int = 0, top: int = 0, right: int = WIDTH, bottom: int = HEIGHT) -> bytes:
    """The screen, or a part of it, as a PNG file."""
    lines = b"".join(b"\0" + screen[(y * WIDTH + left) * 3:(y * WIDTH + right) * 3] for y in range(top, bottom))
    head = struct.pack(">IIBBBBB", right - left, bottom - top, 8, 2, 0, 0, 0)
    chunks = ((b"IHDR", head), (b"IDAT", zlib.compress(lines, 1)), (b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(struct.pack(">I", len(data)) + kind + data
                                           + struct.pack(">I", zlib.crc32(kind + data)) for kind, data in chunks)


def news(desktop: str, screen: bytes, full: bool) -> tuple[str, list[bytes]]:
    """What the MCP client has not seen yet of the screen, and a line that says so. Most actions change
    a small part of the screen, and an agent pays for every picture."""
    old = None if full else last_screens.get(desktop)
    last_screens[desktop] = screen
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


def see(
    desktop: Annotated[str, "Desktop id from up"],
    find: Annotated[str, "Only show controls that contain this text (any case), including hidden ones"] = "",
    wait: Annotated[str, "First wait until this text is in a window title or in view in the window"] = "",
    wait_seconds: Annotated[int, "How long to wait at most, 30 if not given, 10 with still. Alone: just wait this long "
                                 "first"] = -1,
    still: Annotated[bool, "First wait until the screen has reacted to your last input and come to rest. Says what it "
                           "saw. After a menu, a dialog or typed text, and if a load can pause, use wait"] = False,
    quiet_ms: Annotated[int, f"With still: how long nothing may move, {QUIET * 1000:g} if not given"
                        ] = round(QUIET * 1000),
    window: Annotated[int, "Read this window id instead of the front one"] = 0,
    all: Annotated[bool, "Also list controls that are not in view: closed menus, other tabs, scrolled away"] = False,
    save: Annotated[str, "Write the screenshot to this PNG file on the host"] = "",
    full: Annotated[bool, "Only when you no longer have the earlier screenshots: show the whole screen again. "
                          "Without it you get every change, and the whole screen when most of it changed"] = False,
) -> tuple[str, list[bytes]]:
    """Read the screen: windows, the front window's controls with the x y to click, and a screenshot.
    Canvas and game surfaces have no controls; work from the screenshot, whose pixels are the x y you click.
    The screenshot is taken just after the controls are read, so on a moving screen the two can differ.
    Confirm whether a switch or box is on in the screenshot: some apps report it wrongly or not at all.
    wait reads the screen again and again, about once a second in a large app, so it can miss a message that
    shows only briefly. Check what the message announces instead, such as the saved file."""
    path = output_file(save) if save else None
    told = ""
    if still:
        if wait:
            raise Problem("Use wait or still, not both.")
        told = inside(desktop, "python3", "-c", Path(__file__).read_text(), "still", str(quiet_ms / 1000),
                      str(STILL_SECONDS if wait_seconds < 0 else wait_seconds)).decode()
        wait_seconds = 0
    elif not wait:
        time.sleep(max(0, wait_seconds))
    elif wait_seconds < 0:  # 0 looks once
        wait_seconds = 30
    deadline = time.monotonic() + wait_seconds
    while True:
        windows, chosen, found, note = look(desktop, window)
        visible = [describe(w) for w in windows] + [text for text, place in found if place]
        met = not wait or any(wait.lower() in text.lower() for text in visible)
        if met or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    screen = screenshot(desktop)
    if path:
        path.write_bytes(picture(screen))
    part, pictures = news(desktop, screen, full) if server_mode else ("", list[bytes]())

    lines = [*([told] if told else []), "Windows, front first:", *(map(describe, windows) if windows else ["(none)"])]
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
        raise Problem("\n".join(lines), pictures)
    return "\n".join(lines), pictures


def click(
    desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"],
    button: Literal["left", "right", "middle"] = "left",
    count: Annotated[int, "2 for a double click"] = 1,
    hold: Annotated[list[str], "Modifier key held during the click: ctrl, shift or alt"] = [],
) -> str:
    """Click a point on the screen."""
    on_screen(at)
    x, y = at
    if not 1 <= count <= CLICKS:
        raise Problem(f"count must be between 1 and {CLICKS}. Nothing was sent.")
    send(desktop, "click", x=x, y=y, button=button, count=count, modifier=hold)
    return f"Sent {button} click x{count} at {x},{y}"


def move(desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"]) -> str:
    """Move the pointer without clicking, for hover menus and tooltips."""
    on_screen(at)
    x, y = at
    send(desktop, "hover", x=x, y=y)
    return f"Moved the pointer to {x},{y}"


DRAG_SPEED = 600  # pixels a second of a drag through several points: 10 for each frame of a 60 Hz canvas


def drag(
    desktop: Annotated[str, "Desktop id from up"],
    points: Annotated[list[Point], "x y of the start, of any points on the way, and of the end"],
) -> str:
    """Drag with the left button in one stroke: from one point to another, or along a curve through many."""
    if len(points) < 2:
        raise Problem("A drag needs at least two points. Nothing was sent.")
    on_screen(*points)
    (from_x, from_y), (to_x, to_y) = points[0], points[-1]
    if len(points) == 2:
        send(desktop, "drag", from_x=from_x, from_y=from_y, to_x=to_x, to_y=to_y)
        return f"Sent drag from {from_x},{from_y} to {to_x},{to_y}"
    # The driver drags in straight lines only, and one line after another would be several strokes.
    seconds = sum(math.dist(a, b) for a, b in zip(points, points[1:])) / DRAG_SPEED
    act(desktop, "presskey", "drag", str(seconds), *(str(n) for p in points for n in p))
    return f"Sent drag from {from_x},{from_y} to {to_x},{to_y} through {len(points) - 2} points"


def scroll(
    desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"],
    direction: Literal["up", "down", "left", "right"] = "down",
    amount: Annotated[int, "Wheel steps"] = 3,
) -> str:
    """Turn the mouse wheel at a point."""
    on_screen(at)
    x, y = at
    if amount < 1:
        raise Problem("amount must be at least 1. Nothing was sent.")
    for sent in range(0, amount, WHEEL_STEPS):
        send(desktop, "scroll", x=x, y=y, direction=direction, amount=min(WHEEL_STEPS, amount - sent))
    return f"Sent {amount} wheel steps {direction} at {x},{y}"


def type_(desktop: Annotated[str, "Desktop id from up"], text: str) -> str:
    """Type text into whatever has keyboard focus."""
    try:
        # Without a delay the driver sends keys in batches, and Blender then takes "oo" for one held key.
        send(desktop, "type_text", text=text, literal=True, delay_ms=10)
    except Problem as problem:
        if "a modifier key is held" not in str(problem):
            raise
        raise Problem("Nothing was typed, because ctrl, shift, alt or another modifier key is held down. Release it "
                      "first. For combinations such as ctrl+a use key.") from None
    return f"Typed {len(text)} characters"


def key(
    desktop: Annotated[str, "Desktop id from up"],
    keys: Annotated[list[str], "Keys or combinations, pressed in order, e.g. ctrl+a Delete Return"],
    hold_ms: Annotated[int, f"Keep each one down this long, for games and press-and-hold. At most {HOLD_MS}"] = 0,
) -> str:
    """Press keys or hotkeys."""
    if not 0 <= hold_ms <= HOLD_MS:
        raise Problem(f"hold_ms must be between 0 and {HOLD_MS}. Nothing was sent.")
    act(desktop, "presskey", str(hold_ms), *keys)
    return f"Held {' '.join(keys)} for {hold_ms} ms" if hold_ms else f"Pressed {' '.join(keys)}"


def focus(desktop: Annotated[str, "Desktop id from up"], window: Annotated[int, "Window id from see"]) -> str:
    """Bring a window to the front and give it the keyboard."""
    for candidate in windows_of(desktop):
        if candidate["window_id"] == window:
            try:
                cua(desktop, "bring_to_front", pid=candidate["pid"], window_id=window)
            except Problem:  # also raised when an app (Qt) is slow to answer a ping, so ask the window manager
                if f"{window:#x}\n" not in inside(desktop, "xprop", "-root", "_NET_ACTIVE_WINDOW").decode():
                    raise
            return f"Front window: {describe(candidate)}"
    raise Problem(f"No window {window}. Run see for the current ids.")


def script(
    desktop: Annotated[str, "Desktop id from up"],
    code: Annotated[str, "The script"],
    seconds: Annotated[int, f"Stop the script after this long, at most {SCRIPT_SECONDS}"] = 60,
) -> tuple[str, list[bytes]]:
    """Run a small Python script in the desktop. Worth it when things move or must be answered within a second, or
    when the same steps repeat many times. Otherwise use the other tools. Returns what it prints and, like see, the
    screenshot of what changed.
    Functions that you define stay for later scripts in this desktop, with the constants they use, so define each helper
    once.
    An error names the line, so you can go on from there. No imports, try or classes; math is there. A point is
    (x, y) in pixels of the whole screen, or one of the things found. Colors "#rrggbb", regions (x, y, width, height).
    controls(text="") -> [{"text", "x", "y"}], the controls in view that contain text. Reads the whole window, which
    can take seconds on a busy computer: then give the script more seconds
    wait_for(text, seconds=10) -> the control or window with this text
    still(quiet=0.8, seconds=10) waits until the screen has reacted to the last input and come to rest, in place of a
    guessed sleep of a second or more. After a menu, a dialog or typed text, and if a load can pause, wait_for the
    result instead. -> {"state", "text"}: settled, unchanged, busy (an app still computes) or timeout
    blobs(color, region=screen, tolerance=16) -> [{"x", "y", "w", "h", "pixels"}], areas by size, x, y the center
    pixel(point) -> color; grab(region) -> pixels, to compare
    click(point, button="left", count=1); move(point); scroll(point, steps), down > 0
    drag([point, ...], seconds=0.5) in one stroke; key("ctrl+a", "Return"); key_down(k); key_up(k)
    type(text), which is refused while a key such as shift is held down
    fill_field(point, text) replaces what a text field holds, without tabs -> True if the app confirms it, False if it
    cannot tell
    sleep(seconds); now()"""
    if not 1 <= seconds <= SCRIPT_SECONDS:
        raise Problem(f"seconds must be between 1 and {SCRIPT_SECONDS}. Nothing was sent.")
    try:
        killed = "The script was killed: it took all memory, or hung in one step until its time was over."
        guard = f'"$@" || {{ code=$?; [ $code != 137 ] || echo "{killed}" >&2; exit $code; }}'
        # 5 seconds more than the script's own limit, for one that is stuck in a single step and does not notice that.
        out = act(desktop, "sh", "-c", guard, "sh", "timeout", "--foreground", "-s", "KILL", str(seconds + 5),
                  "python3", "-c", Path(__file__).read_text(), "run-script", str(seconds), stdin=code.encode())
        problem = None
    except Problem as stopped:
        problem = stopped
    part, pictures = news(desktop, screenshot(desktop), False) if server_mode else ("", list[bytes]())
    said = str(problem) if problem else out.decode().rstrip("\n") or "(finished, printed nothing)"
    text = "\n".join(filter(None, (said, part)))
    if problem:
        raise Problem(text, pictures)
    return text, pictures


def record(
    desktop: Annotated[str, "Desktop id from up"],
    save: Annotated[str, "Stop the recording and write it to this MP4 file on the host. Without it, start one"] = "",
) -> str:
    """Record the screen. Call once to start, then again with save to stop and get the MP4. A recording does not
    keep an unused desktop from ending."""
    alive = "kill -0 $(cat /tmp/record.pid) 2>/dev/null"
    if not save:
        inside(desktop, "sh", "-c", f"""
            if {alive}; then echo 'Already recording. Stop it with save first.' >&2; exit 1; fi
            ffmpeg -y -v error -f x11grab -framerate 15 -video_size {WIDTH}x{HEIGHT} -i $DISPLAY -c:v libx264 \
              -preset veryfast -pix_fmt yuv420p -movflags +faststart /tmp/record.mp4 >/tmp/record.log 2>&1 </dev/null &
            echo $! >/tmp/record.pid""")
        return "Recording"
    path = output_file(save)
    video = inside(desktop, "sh", "-c", f"""
        if ! [ -f /tmp/record.pid ]; then echo 'Not recording.' >&2; exit 1; fi
        if {alive}; then kill -INT $(cat /tmp/record.pid); while {alive}; do sleep 0.05; done; fi
        if ! [ -s /tmp/record.mp4 ]; then cat /tmp/record.log >&2; exit 1; fi; cat /tmp/record.mp4""")
    path.write_bytes(video)
    inside(desktop, "sh", "-c", "rm /tmp/record.*")  # only now, so that a failed write can be repeated
    return f"Saved {save} ({len(video)} bytes)"


def view(
    desktop: Annotated[str, "Desktop id from up"],
    control: Annotated[bool, "Let the viewer use the mouse and keyboard. Otherwise they can only watch"] = False,
) -> str:
    """Get a link for a person to watch the desktop live in a browser. It opens on this host only, unless
    DESKBOX_VIEW_ADDRESS names an address of this host that other devices reach. It works until the desktop ends,
    which it does not while somebody watches."""
    vnc, web = (5901, 6081) if control else (5900, 6080)
    # The password goes in through stdin, because every user of the host can read process arguments.
    password, port = inside(desktop, "sh", "-c", f"""p=/tmp/viewer-{vnc}
        if ! [ -f $p.password ]; then
          cat >$p.password
          x11vnc -display $DISPLAY -localhost -rfbport {vnc} -forever -shared {'' if control else '-viewonly'} \\
            -passwdfile $p.password -quiet >$p.log 2>&1 </dev/null &
          cd /opt/websockify && python3 -m websockify --web /opt/novnc 127.0.0.1:{web} 127.0.0.1:{vnc} \\
            >$p.web.log 2>&1 </dev/null &
          until grep -q ':{web:04X} ' /proc/net/tcp && grep -q ':{vnc:04X} ' /proc/net/tcp; do sleep 0.05; done
        fi; cat $p.password; echo; cat $p.port 2>/dev/null || echo 0""", stdin=secrets.token_hex(4).encode()
                            ).decode().split()
    host = os.environ.get("DESKBOX_VIEW_ADDRESS") or "127.0.0.1"  # empty would listen on every address
    try:  # use the bridge of an earlier call
        socket.create_connection((host, int(port)), timeout=2).close()
    except OSError:
        started = subprocess.Popen([sys.executable, os.path.abspath(__file__), "bridge", desktop, host, str(web)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        port = cast(IO[bytes], started.stdout).readline().decode().strip()
        if not port:
            raise Problem(f"The viewer could not listen on {host}. Is DESKBOX_VIEW_ADDRESS an address of this host?"
                          ) from None
        inside(desktop, "sh", "-c", f"echo {port} >/tmp/viewer-{vnc}.port")
    # After the #, so the password reaches no log.
    options = f"autoconnect=1&resize=scale&password={password}" + ("" if control else "&view_only=1")
    return f"http://{f'[{host}]' if ':' in host else host}:{port}/vnc.html#{options}"


async def bridge(desktop: str, host: str, web: int) -> None:
    """Forwards a port on this host to the viewer inside the desktop, which has no network of its own, until
    the desktop ends."""

    async def connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Without this, a viewer whose machine vanished would count as watching for ever.
        connection = writer.get_extra_info("socket")
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, VIEWER_LOST_SECONDS // 2)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, max(1, VIEWER_LOST_SECONDS // 12))
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, VIEWER_LOST_SECONDS * 1000)
        child = await asyncio.create_subprocess_exec(
            "docker", "exec", "-i", f"deskbox-{desktop}", "socat", "-", f"TCP:127.0.0.1:{web}",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

        async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
            except OSError:  # reset, or timed out
                pass
            finally:
                sink.close()

        await asyncio.gather(copy(reader, cast(asyncio.StreamWriter, child.stdin)),
                             copy(cast(asyncio.StreamReader, child.stdout), writer))
        await child.wait()

    server = await asyncio.start_server(connect, host, 0)
    print(server.sockets[0].getsockname()[1], flush=True)
    await (await asyncio.create_subprocess_exec("docker", "wait", f"deskbox-{desktop}",
                                                stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.DEVNULL)).wait()


def list_() -> str:
    """List the running desktops on this host. They may belong to other agents: only use ids that you started."""
    return "\n".join(running()) or "(none)"


def down(desktop: Annotated[str, "Desktop id from up"]) -> str:
    """Remove a desktop of yours and everything in it. Works at any time and ends calls that are still running."""
    if desktop not in running():
        raise gone(desktop)
    docker("rm", "--force", f"deskbox-{desktop}")
    last_screens.pop(desktop, None)
    if child := mcp_owned.pop(desktop, None):
        child.wait()
    return f"Removed {desktop}"


COMMANDS: dict[str, Callable[..., Any]] = {
    f.__name__.rstrip("_"): f
    for f in (up, launch, see, click, type_, key, scroll, drag, move, focus, script, exec_, record, view, list_, down)}


def parameters(function: Callable[..., Any]) -> list[tuple[str, Any, str, Any]]:
    """(name, type, description, default) for each parameter of a command."""
    out = []
    for p in inspect.signature(function).parameters.values():
        kind, about = get_args(p.annotation)[:2] if get_origin(p.annotation) is Annotated else (p.annotation, "")
        out.append((p.name, kind, about, p.default))
    return out


# ------------------------------------------------------------------ scripts, in the desktop

SYNTAX = (ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For, ast.While, ast.If, ast.Break,
          ast.Continue, ast.Pass, ast.FunctionDef, ast.Return, ast.Global, ast.Nonlocal, ast.Assert, ast.arguments,
          ast.arg, ast.Lambda, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Call, ast.keyword, ast.IfExp,
          ast.NamedExpr, ast.Subscript, ast.Slice, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Starred, ast.ListComp,
          ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.JoinedStr, ast.FormattedValue,
          ast.Constant, ast.Name, ast.Attribute, ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)
# Methods of plain values. format is left out, because its text can reach any attribute.
METHODS = {*"""append extend insert pop remove sort reverse index count copy clear keys values items get update
    setdefault add discard union split splitlines strip lstrip rstrip join lower upper replace startswith endswith
    isdigit find""".split(), *(name for name in dir(math) if not name.startswith("_"))}
BUILTINS = {f.__name__: f for f in (abs, all, any, bool, dict, divmod, enumerate, filter, float, int, len, list, map,
                                    max, min, range, reversed, round, set, sorted, str, sum, tuple, zip)}
Region = tuple[int, int, int, int]
Place = tuple[float, float] | dict[str, Any]  # a point, or something that a script found


class Timeout(Exception):
    pass


def parsed(code: str) -> ast.Module:
    """Refuses everything that could reach outside the functions a script gets. Without attributes other than METHODS,
    and without imports, no value leads to a file, a process or the network."""
    try:
        tree = ast.parse(code, "script")
        compile(tree, "script", "exec")  # finds more, such as a return outside a function
    except SyntaxError as error:
        raise Problem(f"Line {error.lineno}: {error.msg}. Nothing was sent.") from None
    except (ValueError, RecursionError, MemoryError) as error:  # a null character, or nested too deeply
        raise Problem(f"The script cannot be read: {error}. Nothing was sent.") from None
    for node in ast.walk(tree):
        what = ""
        if not isinstance(node, SYNTAX):
            what = type(node).__name__.lower()
        elif isinstance(node, ast.Attribute) and node.attr not in METHODS:
            what = f".{node.attr}"
        elif (name := next((getattr(node, f) for f in ("id", "name", "arg") if hasattr(node, f)), "") or ""
              ).startswith("__"):
            what = name
        if what:
            raise Problem(f"Line {getattr(node, 'lineno', '?')}: {what} is not available in scripts. Nothing was sent.")
    return tree


HELPERS = Path("/tmp/deskbox-helpers")  # in the desktop: a file for each function that scripts defined


# What changes a list, dict or set in place.
CHANGES = {*"append extend insert pop remove sort reverse clear update setdefault add discard".split()}


def constants(tree: ast.Module) -> dict[str, ast.stmt]:
    """What a script sets once, outside its functions, to a plain value, and never changes."""
    outside: list[ast.AST] = [*tree.body]
    for node in outside:  # grows
        if not isinstance(node, (ast.FunctionDef, ast.Lambda)):
            outside += ast.iter_child_nodes(node)
    given = [node.id for node in outside if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
    changed = {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.value, ast.Name):
            if node.attr in CHANGES if isinstance(node, ast.Attribute) else isinstance(node.ctx, ast.Store):
                changed.add(node.value.id)
    found = dict[str, ast.stmt]()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value and plain(node.value):
            names = [name.id if isinstance(name, ast.Name) else ""
                     for name in (node.targets if isinstance(node, ast.Assign) else [node.target])]
            if all(given.count(name) == 1 and name not in changed for name in names):  # the line stays as a whole
                found |= dict.fromkeys(names, node)
    return found


def plain(node: ast.expr) -> bool:
    with contextlib.suppress(ValueError, TypeError):
        ast.literal_eval(node)
        return True
    return False


def globals_of(table: symtable.SymbolTable) -> set[str]:
    """The names that a function and those in it take from outside, or that its default values use."""
    outer = table.get_type() == "module"
    return {symbol.get_name() for symbol in table.get_symbols()
            if symbol.is_global() or outer and symbol.is_referenced()}.union(*map(globals_of, table.get_children()))


def keep(tree: ast.Module) -> list[str]:
    """Saves the functions of a script for later ones, and says which do not stay. This happens before the script runs,
    so it does not matter how that ends. The newest function of a name counts.
    Each is saved inside a function that holds the constants it uses, so they are its own. Loading it computes nothing
    but plain values, and gives a name to nothing but the function."""
    HELPERS.mkdir(exist_ok=True)
    fixed, notes = constants(tree), list[str]()
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    for name, original in functions.items():
        function = cast(ast.FunctionDef, ast.parse(ast.unparse(original)).body[0])
        function.returns = None  # annotations would be computed too
        for argument in (node for node in ast.walk(function.args) if isinstance(node, ast.arg)):
            argument.annotation = None
        file, why = HELPERS / f"{name}.py", ""
        if name in (*dir(Hands), *BUILTINS, "print", "math"):
            why = "scripts already have a function of that name"
        elif function.decorator_list:
            why = "it has a decorator"
        elif not all(plain(value) or isinstance(value, ast.Name) and value.id in fixed
                     for value in (*function.args.defaults, *function.args.kw_defaults) if value):
            why = "one of its default values is computed"
        if why:
            notes.append(f"{name} does not stay for later scripts: {why}.")
            file.unlink(missing_ok=True)  # an older one would answer in its place
            continue
        used = globals_of(symtable.symtable(ast.unparse(function), "script", "exec"))
        made = ast.parse(f"def {name}():\n    return {name}\n{name} = {name}()")
        cast(ast.FunctionDef, made.body[0]).body[:0] = [*(fixed[n] for n in fixed if n in used), function]
        part = file.with_suffix(f".{os.getpid()}")
        part.write_text(ast.unparse(made))
        part.replace(file)
    return notes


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
    on_screen((round(x), round(y)))
    return x, y


def helper(name: str) -> Any:
    """A program of the image as a module: the tools run it, and a script calls its functions."""
    loader = importlib.machinery.SourceFileLoader(name, f"/usr/local/bin/{name}")
    module = importlib.util.module_from_spec(importlib.machinery.ModuleSpec(name, loader))
    loader.exec_module(module)
    return module


class Hands:
    """What a script can do. Its public methods are the functions of the script."""

    def __init__(self) -> None:
        self._keys = helper("presskey")
        self._screen = helper("grab")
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
        self._screen.remember()
        self._sent.append(f"line {self._line()}: {text}")

    def _release(self) -> None:
        for number in (1, 2, 3):
            self._keys.button(number, 0)
        for codes in self._held.values():
            self._keys.send(codes, 0)

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def controls(self, text: str = "") -> list[dict[str, Any]]:
        found = [(label.strip(), place.split()) for label, place in look(HERE, 0)[2] if place.startswith("@")]
        return [{"text": label, "x": int(place[1]), "y": int(place[2])} for label, place in found
                if text.lower() in label.lower()]

    def wait_for(self, text: str, seconds: float = 10) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while True:
            if found := self.controls(text):
                return found[0]
            for w in windows_of(HERE):
                if text.lower() in w["title"].lower():
                    return {"text": w["title"], "x": w["x"] + w["width"] // 2, "y": w["y"] + w["height"] // 2}
            if time.monotonic() > deadline:
                raise Problem(f"{text!r} did not appear within {seconds} seconds")
            time.sleep(0.05)

    def still(self, quiet: float = QUIET, seconds: float = STILL_SECONDS) -> dict[str, str]:
        if not 0 < quiet <= seconds <= SCRIPT_SECONDS:
            raise Problem(f"The quiet time must be more than 0 and at most the {seconds} seconds of the whole wait, "
                          f"and these at most {SCRIPT_SECONDS}.")
        start = time.monotonic()
        input_at = start - self._screen.idle()
        before = self._screen.before()  # None if there was no input yet
        row = self._screen.pointer()[1] // TILE

        def answered(screen: bytes) -> bool:
            """Whether more has changed than a control under the pointer, which often lights up long before the app
            has done what it was told to. Buttons, fields and rows of lists are at most 2 * ROW + 1 squares high."""
            return before is None or sum(abs(y - row) > ROW for _, y in tiles(before, screen, 4)) > SMALL

        # Everything is compared with the screen after the last large change, and not with the one just before. So a
        # cursor, a clock or a spinner stays one small difference, and slow progress adds up to a large one.
        rest = seen = self._screen.screen()
        since, small, most = start, set[tuple[int, int]](), 0
        spread = start  # when something small last took up more room than before: progress does so again and again
        began = answered(seen)
        work = [(start, worked())]
        while True:
            time.sleep(0.05)
            now, screen = time.monotonic(), self._screen.screen()
            if screen != seen:
                seen, moved = screen, tiles(rest, screen, 4)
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
        changed = tiles(before, seen, 4) if before else set()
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
        if state != "settled":
            self._notes.append(f"line {self._line()}, still: {text}")
        return {"state": state, "text": text}

    def grab(self, region: Region) -> bytes:
        x, y, width, height = map(round, region)
        if width < 1 or height < 1:
            raise Problem(f"The region {region} is empty. Regions are (x, y, width, height).")
        on_screen((x, y), (x + width - 1, y + height - 1))
        return bytes(self._screen.area(x, y, width, height))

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

    def click(self, at: Place, button: str = "left", count: int = 1) -> None:
        x, y = spot(at)
        number = {"left": 1, "middle": 2, "right": 3}[button]
        self._log(f"click {round(x)},{round(y)}")
        self._keys.motion(x, y)
        for _ in range(count):
            self._keys.button(number, 1)
            time.sleep(self._keys.GAP)
            self._keys.button(number, 0)
            time.sleep(self._keys.GAP)

    def move(self, at: Place) -> None:
        x, y = spot(at)
        self._log(f"move {round(x)},{round(y)}")
        self._keys.motion(x, y)

    def scroll(self, at: Place, steps: int) -> None:
        x, y = spot(at)
        self._log(f"scroll {round(x)},{round(y)} by {steps}")
        self._keys.motion(x, y)
        for _ in range(abs(steps)):
            self._keys.button(5 if steps > 0 else 4, 1)
            self._keys.button(5 if steps > 0 else 4, 0)
            time.sleep(self._keys.GAP)

    def drag(self, points: list[Place], seconds: float = 0.5) -> None:
        spots = [spot(point) for point in points]
        if len(spots) < 2:
            raise Problem("A drag needs at least two points")
        self._log(f"drag through {len(spots)} points from {spots[0]} to {spots[-1]}")
        self._keys.drag(spots, seconds)

    def key(self, *keys: str) -> None:
        self._log(f"key {' '.join(keys)}")
        self._keys.press(list(keys), 0)

    def key_down(self, key: str) -> None:
        self._log(f"key_down {key}")
        self._held[key] = self._keys.combination_codes(key)
        self._keys.send(self._held[key], 1)

    def key_up(self, key: str) -> None:
        self._log(f"key_up {key}")
        self._keys.send(self._held.pop(key, None) or self._keys.combination_codes(key), 0)

    def type(self, text: str) -> None:
        self._log(f"type {text[:40]!r}")
        self._enter(text)

    def _enter(self, text: str) -> None:
        # Cua Driver changes the keyboard for letters without a key, and back afterwards. While Chromium reads a changed
        # keyboard, it handles keys before a click that was sent ahead of them, and the text lands in another field.
        pause = 0.0 if all(self._keys.has_key(character) for character in text) else CHANGED
        time.sleep(pause)
        type_(HERE, text)
        time.sleep(pause)

    def _field(self, x: float, y: float) -> dict[str, Any] | None:
        """What has the keyboard after a click there, or None if the front app does not describe itself."""
        if not (window := windows_of(HERE)[:1]):
            return {"role": "", "field": False}
        at = [str(round(n)) for n in (window[0]["pid"], x, y, window[0]["x"], window[0]["y"])]
        found: dict[str, Any] | None = json.loads(inside(HERE, "accessible", "field", *at))
        return found

    def fill_field(self, at: Place, text: str) -> bool:
        if "\t" in text:
            raise Problem("Nothing was typed, because a tab moves the keyboard to the next field. Fill each field by "
                          "itself. In a text area where a tab is a character, use click, key and type")
        x, y = spot(at)
        self.click(at)
        deadline = time.monotonic() + ANSWER_SECONDS
        if (field := self._field(x, y)) and not field["role"]:
            look(HERE, 0)  # Chromium describes its pages only after somebody has read them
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


def worked() -> float:
    """The CPU seconds that the programs in the desktop have used so far, with those that they started and that ended.
    Without this process and what draws, records and shows the screen."""
    recorder = Path("/tmp/record.pid")
    ours = {str(os.getpid()), recorder.read_text().strip() if recorder.exists() else ""}
    ticks = 0
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):  # it has ended
            name, _, numbers = stat.read_text().partition("(")[2].rpartition(") ")
            if stat.parent.name not in ours and name not in ("Xvfb", "x11vnc"):
                ticks += sum(map(int, numbers.split()[11:15]))
    return ticks / os.sysconf("SC_CLK_TCK")


def centers(changed: set[tuple[int, int]]) -> str:
    return " and ".join(f"{(left + right) // 2},{(top + bottom) // 2}" for left, top, right, bottom in around(changed))


def shorten(text: str, limit: int, left_out: int = 0) -> str:
    """Keeps both ends of a long text: how it began and where it got to."""
    if len(text) <= limit and not left_out:
        return text
    head, tail = text[:limit // 2], text[-(limit // 2):]
    return f"{head}\n({len(text) - len(head) - len(tail) + left_out} characters left out)\n{tail}"


def quoted(source: str, line: int | None) -> str:
    return repr(shorten(source.splitlines()[(line or 1) - 1].strip(), LINE))


class Output:
    """What a script prints. It never holds more than it can return."""

    def __init__(self) -> None:
        self.kept, self.left_out = "", 0

    def print(self, *values: Any, sep: str = " ", end: str = "\n") -> None:
        self.kept += sep.join(map(str, values)) + end
        if (more := len(self.kept) - PRINTED) > 0:
            self.kept = self.kept[:PRINTED // 2] + self.kept[PRINTED // 2 + more:]
            self.left_out += more


def run_script(code: str, seconds: int) -> None:
    """Runs in the desktop. All that a script can say leaves through one of the calls of shorten here."""
    try:
        tree = parsed(code)
    except Problem as problem:
        sys.exit(shorten(str(problem), PRINTED))
    not_kept = keep(tree)
    hands, output = Hands(), Output()
    names = {name: getattr(hands, name) for name in dir(hands) if not name.startswith("_")}

    def stop(*_: Any) -> None:
        raise Timeout(f"The script was still running after {seconds} seconds")

    signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    stopped = ""
    known = {**names, "print": output.print, "math": math, "__builtins__": BUILTINS}
    sources, parts = {"script": code}, [tree]
    for part in parts:  # grows by the functions of earlier scripts that this one names, and those that they name
        for name in {node.id for node in ast.walk(part) if isinstance(node, ast.Name)}:
            file = HELPERS / f"{name}.py"
            if file.name not in sources and file.exists():
                sources[file.name] = file.read_text()
                parts.append(ast.parse(sources[file.name]))
                exec(compile(parts[-1], file.name, "exec"), known)
    quotable = not any("fill_field" in source for source in sources.values())  # a line can hold a password
    try:
        exec(compile(tree, "script", "exec"), known)
    except (Exception, SystemExit) as error:
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename in sources]
        inner = [frame for frame in frames if frame.filename == "script"][-1:]
        if frames[-1:] != inner:  # in a function that an earlier script defined
            inner.append(frames[-1])
        kind = "" if isinstance(error, (Problem, Timeout, SystemExit)) else f"{type(error).__name__}: "
        places = [(f"line {frame.lineno}" if frame.filename == "script" else frame.name) + (
            f", {quoted(sources[frame.filename], frame.lineno)}" if quotable else "") for frame in inner]
        where = ", in ".join(places) or "the start"
        sent = "; ".join(shorten(item, LINE) for item in hands._sent[-5:]) or "nothing"
        why = f"{kind}{error}".replace(" Nothing was sent.", "")  # true for this step, not for those before it
        stopped = (f"Stopped at {where}: {shorten(why, PRINTED // 4)}\n"
                   f"{len(hands._sent)} inputs were sent, the last ones: {sent}")
    finally:
        signal.alarm(0)
        hands._release()
    hands._notes += not_kept
    if hands._unread:
        hands._notes.append("The app does not say what these fields hold, so check them in the screenshot: "
                            + ", ".join(hands._unread))
    notes = shorten("".join(f"Note: {note}\n" for note in hands._notes), PRINTED // 4)
    said = shorten(output.kept, PRINTED - len(stopped) - len(notes), output.left_out)
    said += "\n" * bool(notes and said and not said.endswith("\n")) + notes
    if stopped:
        sys.exit(f"{stopped}\n{said}")
    sys.stdout.write(said)


# ------------------------------------------------------------------ MCP over stdio

server_mode = False


POINT = {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}


def fits(value: Any, kind: dict[str, Any]) -> bool:
    """Whether a value matches its schema."""
    if kind["type"] == "array":
        return (isinstance(value, list) and kind.get("minItems", 0) <= len(value) <= kind.get("maxItems", len(value))
                and all(fits(item, kind["items"]) for item in value))
    python = {"string": str, "integer": int, "boolean": bool}[kind["type"]]
    return type(value) is python and value in kind.get("enum", [value])


def schema(function: Callable[..., Any]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required = []
    for name, kind, about, default in parameters(function):
        if get_origin(kind) is Literal:
            entry: dict[str, Any] = {"type": "string", "enum": list(get_args(kind))}
        elif kind == Point:
            entry = dict(POINT)
        elif get_origin(kind) is list:
            entry = {"type": "array", "items": dict(POINT) if kind == list[Point] else {"type": "string"}}
        else:
            entry = {"type": {str: "string", int: "integer", bool: "boolean"}[kind]}
        if name == "desktop":  # a client's desktops are known, and an id in every call is a quarter of what it writes
            about = "Only needed when you have several desktops"
        if about:
            entry["description"] = about
        properties[name] = entry
        if default is inspect.Parameter.empty and name != "desktop":
            required.append(name)
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def check(name: str, arguments: Any) -> None:
    """Refuses arguments that do not match the schema, before anything is sent to a desktop."""
    if name not in COMMANDS:
        raise Problem(f"Unknown tool {name!r}")
    spec = schema(COMMANDS[name])
    if not isinstance(arguments, dict):
        raise Problem("The arguments must be an object")
    if wrong := set(arguments) - set(spec["properties"]):
        raise Problem(f"Unknown argument {', '.join(sorted(wrong))}. {name} takes: {', '.join(spec['properties'])}")
    if missing := set(spec["required"]) - set(arguments):
        raise Problem(f"Missing argument {', '.join(sorted(missing))}")
    if "desktop" in spec["properties"] and "desktop" not in arguments:
        mine = held()
        raise Problem(f"You have {len(mine)} desktops: {', '.join(mine)}. Say which one with desktop." if mine else
                      "You have no desktop. Start one with up.")
    for argument, value in arguments.items():
        kind = spec["properties"][argument]
        if not fits(value, kind):
            lists = {"string": "a list of strings", "integer": "[x, y]", "array": "a list of [x, y]"}
            wanted = lists[kind["items"]["type"]] if kind["type"] == "array" else f"of type {kind['type']}"
            raise Problem(f"{argument} must be {' or '.join(kind['enum']) if 'enum' in kind else wanted}, "
                          f"not {json.dumps(value)}. Nothing was sent.")


def held() -> list[str]:
    """The desktops that this connection started and that still run."""
    return [desktop for desktop, child in list(mcp_owned.items()) if child.poll() is None]


def call(name: str, arguments: Any) -> dict[str, Any]:
    pictures = list[bytes]()
    try:
        check(name, arguments)
        result = COMMANDS[name](**arguments)
        text, pictures = result if isinstance(result, tuple) else (result, [])
        failed = False
    except Problem as problem:
        text, pictures, failed = str(problem), problem.pictures, True
    except Exception as error:  # a bug in one call must not end the desktops of the others
        text, failed = f"{type(error).__name__}: {error}", True
    content = [{"type": "text", "text": text}]
    content += [{"type": "image", "data": base64.b64encode(png).decode(), "mimeType": "image/png"} for png in pictures]
    return {"content": content, **({"isError": True} if failed else {})}


class Cancellation:
    """Lets the client end a running call. Commands and input need it: every other call ends by itself."""

    def __init__(self) -> None:
        self.thread = threading.local()
        self.asked: set[Any] = set()
        self.stops: dict[Any, Callable[[], Any]] = {}

    def on_cancel(self, stop: Callable[[], Any]) -> None:
        if (request := getattr(self.thread, "request", None)) is not None:
            self.stops[request] = stop
            if request in self.asked:
                stop()

    def cancelled(self) -> bool:
        return getattr(self.thread, "request", None) in self.asked

    def cancel(self, request: Any) -> None:
        self.asked.add(request)
        if stop := self.stops.get(request):
            threading.Thread(target=stop, daemon=True).start()


cancellation = Cancellation()


def mcp() -> None:
    """Serves the commands as MCP tools over stdio. up holds each desktop by a pipe that ends with this process."""
    global server_mode
    server_mode = True
    tools = [{"name": name, "description": inspect.cleandoc(f.__doc__ or ""), "inputSchema": schema(f),
              "annotations": {"readOnlyHint": name == "list", "destructiveHint": name == "down",
                              "openWorldHint": False}}
             for name, f in COMMANDS.items()]
    writing = threading.Lock()
    latest: dict[str, threading.Thread] = {}  # the last call for each desktop

    def answer(request: Any, **reply: Any) -> None:
        with writing:
            print(json.dumps({"jsonrpc": "2.0", "id": request, **reply}), flush=True)

    def work(request: Any, name: str, arguments: Any, previous: threading.Thread | None) -> None:
        if previous:
            previous.join()
        cancellation.thread.request = request
        result = None if request in cancellation.asked else call(name, arguments)
        cancellation.stops.pop(request, None)
        if request not in cancellation.asked:
            answer(request, result=result)
        else:  # the client never got this picture
            last_screens.pop(str(arguments.get("desktop", "")), None)

    def handle(message: dict[str, Any]) -> None:
        method, params, request = message.get("method"), message.get("params") or {}, message.get("id")
        if method == "notifications/cancelled":
            cancellation.cancel(params["requestId"])
        elif request is None or not method:
            pass  # another notification, or a reply to a request we never send
        elif method == "initialize":
            answer(request, result={
                "protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "deskbox", "version": VERSION},
                "instructions": "Private Linux desktops for testing GUI apps. Call up (mount the folder your app "
                                "is in), launch the app, then loop: see, act, see. Actions report only that input "
                                "was sent. Desktops end when this connection does. For web pages use a browser tool."})
        elif method == "tools/list":
            answer(request, result={"tools": tools})
        elif method == "tools/call":
            # Calls run side by side, but those for one desktop in the order they came. Only down does not wait: it
            # ends the desktop, and with it a call that is stuck.
            name, arguments = str(params.get("name")), params.get("arguments") or {}
            if isinstance(arguments, dict) and "desktop" not in arguments and len(mine := held()) == 1:
                if name in COMMANDS and "desktop" in inspect.signature(COMMANDS[name]).parameters:
                    arguments = {"desktop": mine[0], **arguments}
            desktop = str(arguments.get("desktop", "")) if isinstance(arguments, dict) and name != "down" else ""
            thread = threading.Thread(target=work, args=(request, name, arguments, latest.get(desktop)), daemon=True)
            if desktop:
                latest[desktop] = thread
            thread.start()
        elif method == "ping":
            answer(request, result={})
        else:
            answer(request, error={"code": -32601, "message": f"No method {method}"})

    for line in sys.stdin.buffer:
        if line.strip():
            try:
                handle(json.loads(line))
            except Exception as error:  # not JSON, or not a request: only this line is lost
                answer(None, error={"code": -32600, "message": f"Not a valid request: {type(error).__name__}: {error}"})


# ------------------------------------------------------------------ command line


def run() -> None:
    parser = argparse.ArgumentParser(prog="deskbox", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="name", required=True, metavar="COMMAND")
    for name, function in COMMANDS.items():
        doc = inspect.cleandoc(function.__doc__ or "")
        sub = commands.add_parser(name, help=doc.splitlines()[0], description=doc,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
        for param, kind, about, default in parameters(function):
            if param == "full":
                continue  # --save always writes the whole screen
            if default is inspect.Parameter.empty:
                several: dict[str, Any] = {"command": argparse.REMAINDER, "keys": "+", "points": "+", "at": 2}
                number = param in ("at", "points") or kind is int
                sub.add_argument(param, type=int if number else str, help=about, nargs=several.get(param),
                                 metavar=("X", "Y") if param == "at" else None)
            elif kind is bool:
                sub.add_argument(f"--{param.replace('_', '-')}", action="store_true", help=about)
            elif get_origin(kind) is list:
                sub.add_argument(f"--{param.replace('_', '-')}", action="append", default=[], help=about,
                                 metavar=param.upper())
            else:
                sub.add_argument(f"--{param.replace('_', '-')}", type=int if kind is int else str, default=default,
                                 help=about, choices=get_args(kind) or None)
    about_mcp = "Serve the commands as MCP tools over stdio. Desktops end when the client disconnects or dies."
    commands.add_parser("mcp", help=about_mcp, description=about_mcp)
    if sys.argv[1:2] == ["run-script"]:  # started by script, in the desktop
        global in_desktop
        in_desktop = True
        Path("/proc/self/oom_score_adj").write_text("1000")  # when memory runs out, end the script and not the app
        return run_script(sys.stdin.read(), int(sys.argv[2]))
    if sys.argv[1:2] == ["still"]:  # started by see, in the desktop
        in_desktop = True
        try:
            return print(Hands().still(float(sys.argv[2]), float(sys.argv[3]))["text"], end="")
        except Problem as problem:
            sys.exit(str(problem))
    if sys.argv[1:2] == ["bridge"]:  # started by view
        return asyncio.run(bridge(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    args = vars(parser.parse_args())
    name = args.pop("name")
    if name == "mcp":
        return mcp()
    if numbers := args.get("points"):
        if len(numbers) % 2:
            raise Problem("Each point needs an x and a y. Nothing was sent.")
        args["points"] = list(zip(numbers[::2], numbers[1::2]))
    if args.get("command", [])[:1] == ["--"]:
        del args["command"][0]
    result = COMMANDS[name](**args)
    print(result[0] if isinstance(result, tuple) else result)


def main() -> None:
    try:
        run()
    except Problem as problem:
        sys.exit(f"deskbox: {problem}")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
