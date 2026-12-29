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
import asyncio
import contextlib
import inspect
import json
import os
import pwd
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from collections.abc import Callable
from typing import IO, Annotated, Any, Literal, cast, get_args, get_origin

VERSION = "0.5.0"
IMAGES = (f"deskbox:{VERSION}", f"ghcr.io/chhoumann/deskbox:{VERSION}")  # built on this host, published
# An agent can be silent for one long foreground command (10 minutes in Claude Code) plus its own
# thinking. An idle desktop costs little, a desktop lost in the middle of a task costs the task.
LEASE_SECONDS = 30 * 60
MEMORY = "4g"  # two to three times what Obsidian or Blender used in our tests
VIEWER_LOST_SECONDS = 120  # how long the machine of a viewer may be silent, e.g. while it changes networks
CPUS = "4"  # software rendering would otherwise take every core of a shared host


Point = tuple[int, int]


class Problem(Exception):
    """An error the caller can act on. Its text says what to do next."""

    def __init__(self, text: str, pictures: list[str] = []) -> None:
        super().__init__(text)
        self.pictures = pictures


# ------------------------------------------------------------------ containers

mcp_owned: dict[str, subprocess.Popen[bytes]] = {}  # desktops held by this MCP connection
CLIENT = secrets.token_hex(4)  # the name under which a desktop keeps the last screen that this MCP client saw
lost: set[str] = set()  # the desktops whose last answer the client never got


def docker(*args: str) -> bytes:
    # Always give it a stdin of its own: ours carries the MCP client's next requests.
    done = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        raise Problem((done.stderr + done.stdout).decode(errors="replace").strip() or f"docker {args[0]} failed")
    return done.stdout


def running() -> dict[str, str]:
    """The desktops on this host, each with the version of its image. Before 0.2.1 images did not name it."""
    lines = docker("ps", "--filter", "label=deskbox", "--format", '{{.Names}} {{.Label "deskbox.version"}}').decode()
    desktops = (line.partition(" ") for line in lines.splitlines())
    return {name.removeprefix("deskbox-"): version for name, _, version in desktops}


def gone(desktop: str) -> Problem:
    return Problem(f"No desktop {desktop!r}. It may have ended. Start one with: deskbox up")


def ask(desktop: str, tool: str, arguments: dict[str, Any], save: Path | None = None) -> dict[str, Any]:
    """Has the desktop do something and returns its answer. image/PROTOCOL.md describes both. The desktop stops at once
    when the client cancels the call or when this process dies, however it dies: both close the pipe."""
    request: dict[str, Any] = {"tool": tool, "arguments": arguments}
    if server_mode:
        request |= {"client": CLIENT, "lost": desktop in lost}
        lost.discard(desktop)
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            ["docker", "exec", "-i", f"deskbox-{desktop}", "inside", VERSION], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=errors) as child:
        pipe, output = cast(IO[bytes], child.stdin), cast(IO[bytes], child.stdout)
        with contextlib.suppress(BrokenPipeError):  # the desktop is gone, which the exit code says too
            pipe.write(json.dumps(request).encode() + b"\n")
            pipe.flush()
        cancellation.on_cancel(pipe.close)
        line, file = output.readline(), output.read()
        if child.wait():
            desktops = running()
            if desktop not in desktops:
                raise gone(desktop)
            if desktops[desktop] != VERSION:
                raise Problem(f"Desktop {desktop} runs deskbox {desktops[desktop] or 'before 0.2.1'}, and this is "
                              f"{VERSION}. Start a new one with: deskbox up")
            errors.seek(0)
            raise Problem(errors.read().decode(errors="replace").strip() or f"{tool} failed")
    if save and file:
        save.write_bytes(file)
    answer: dict[str, Any] = json.loads(line)
    if answer["failed"]:
        raise Problem(answer["text"], answer["pictures"])
    return answer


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
# Each function is one CLI command and one MCP tool. Its signature is the interface of both. What has no body here is
# done in the desktop, which also knows the value of an argument that is left out, shown as `...` here.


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
) -> None:
    """Start an app and wait until it opens a window. The app keeps running afterwards. Close it and launch it
    again to restart it; its settings stay until the desktop ends."""


def see(
    desktop: Annotated[str, "Desktop id from up"],
    find: Annotated[str, "Only show controls that contain this text (any case), including hidden ones"] = ...,
    wait: Annotated[str, "First wait until this text is in a window title or in view in the window"] = ...,
    wait_seconds: Annotated[int, "How long to wait at most, 30 if not given, 10 with still. Alone: just wait this long "
                                 "first"] = ...,
    still: Annotated[bool, "First wait until the screen has reacted to your last input and come to rest. Says what it "
                           "saw. After a menu, a dialog or typed text, and if a load can pause, use wait"] = ...,
    quiet_ms: Annotated[int, "With still: how long nothing may move, 800 if not given"] = ...,
    window: Annotated[int, "Read this window id instead of the front one"] = ...,
    all: Annotated[bool, "Also list controls that are not in view: closed menus, other tabs, scrolled away"] = ...,
    save: Annotated[str, "Write the screenshot to this PNG file on the host"] = ...,
    full: Annotated[bool, "Only when you no longer have the earlier screenshots: show the whole screen again. "
                          "Without it you get every change, and the whole screen when most of it changed"] = ...,
) -> None:
    """Read the screen: windows, the front window's controls with the x y to click, and a screenshot.
    Canvas and game surfaces have no controls; work from the screenshot, whose pixels are the x y you click.
    The screenshot is taken just after the controls are read, so on a moving screen the two can differ.
    Confirm whether a switch or box is on in the screenshot: some apps report it wrongly or not at all.
    wait reads the screen again and again, about once a second in a large app, so it can miss a message that
    shows only briefly. Check what the message announces instead, such as the saved file."""


def click(
    desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"],
    button: Literal["left", "right", "middle"] = ...,
    count: Annotated[int, "2 for a double click"] = ...,
    hold: Annotated[list[str], "Modifier key held during the click: ctrl, shift or alt"] = ...,
) -> None:
    """Click a point on the screen."""


def move(desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"]) -> None:
    """Move the pointer without clicking, for hover menus and tooltips."""


def drag(
    desktop: Annotated[str, "Desktop id from up"],
    points: Annotated[list[Point], "x y of the start, of any points on the way, and of the end"],
) -> None:
    """Drag with the left button in one stroke: from one point to another, or along a curve through many."""


def scroll(
    desktop: Annotated[str, "Desktop id from up"], at: Annotated[Point, "x y"],
    direction: Literal["up", "down", "left", "right"] = ...,
    amount: Annotated[int, "Wheel steps"] = ...,
) -> None:
    """Turn the mouse wheel at a point."""


def type_(desktop: Annotated[str, "Desktop id from up"], text: str) -> None:
    """Type text into whatever has keyboard focus."""


def key(
    desktop: Annotated[str, "Desktop id from up"],
    keys: Annotated[list[str], "Keys or combinations, pressed in order, e.g. ctrl+a Delete Return"],
    hold_ms: Annotated[int, "Keep each one down this long, for games and press-and-hold. At most 10000"] = ...,
) -> None:
    """Press keys or hotkeys."""


def focus(desktop: Annotated[str, "Desktop id from up"], window: Annotated[int, "Window id from see"]) -> None:
    """Bring a window to the front and give it the keyboard."""


def script(
    desktop: Annotated[str, "Desktop id from up"],
    code: Annotated[str, "The script"],
    seconds: Annotated[int, "Stop the script after this long, at most 600"] = ...,
) -> None:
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


def exec_(
    desktop: Annotated[str, "Desktop id from up"],
    command: Annotated[list[str], "Command to run inside, e.g. cat FILE, or xclip -o -selection clipboard"],
) -> None:
    """Run a command inside the desktop to completion and return its output. Use launch for apps."""


def record(
    desktop: Annotated[str, "Desktop id from up"],
    save: Annotated[str, "Stop the recording and write it to this MP4 file on the host. Without it, start one"] = "",
) -> str:
    """Record the screen. Call once to start, then again with save to stop and get the MP4. A recording does not
    keep an unused desktop from ending."""
    if not save:
        return str(ask(desktop, "record", {})["text"])
    path = output_file(save)
    ask(desktop, "record", {"save": True}, path)
    ask(desktop, "record", {"saved": True})  # only now, so that a failed write can be repeated
    return f"Saved {save} ({path.stat().st_size} bytes)"


def view(
    desktop: Annotated[str, "Desktop id from up"],
    control: Annotated[bool, "Let the viewer use the mouse and keyboard. Otherwise they can only watch"] = False,
) -> str:
    """Get a link for a person to watch the desktop live in a browser. It opens on this host only, unless
    DESKBOX_VIEW_ADDRESS names an address of this host that other devices reach. It works until the desktop ends,
    which it does not while somebody watches."""
    viewer = ask(desktop, "view", {"control": control})
    # An empty host would listen on every address.
    host, port = os.environ.get("DESKBOX_VIEW_ADDRESS") or "127.0.0.1", viewer["port"]
    try:  # use the bridge of an earlier call
        socket.create_connection((host, port), timeout=2).close()
    except OSError:
        started = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "bridge", desktop, host, str(viewer["web"])],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        port = int(cast(IO[bytes], started.stdout).readline() or 0)
        if not port:
            raise Problem(f"The viewer could not listen on {host}. Is DESKBOX_VIEW_ADDRESS an address of this host?"
                          ) from None
        ask(desktop, "view", {"control": control, "port": port})
    # After the #, so the password reaches no log.
    options = f"autoconnect=1&resize=scale&password={viewer['password']}" + ("" if control else "&view_only=1")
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
    lost.discard(desktop)
    if child := mcp_owned.pop(desktop, None):
        child.wait()
    return f"Removed {desktop}"


COMMANDS: dict[str, Callable[..., Any]] = {
    f.__name__.rstrip("_"): f
    for f in (up, launch, see, click, type_, key, scroll, drag, move, focus, script, exec_, record, view, list_, down)}


HERE = ("up", "record", "view", "list", "down")  # the commands that have a body


def perform(name: str, arguments: dict[str, Any]) -> tuple[str, list[str]]:
    """Carries out a command. Returns its text and its pictures, which are PNG files in base64."""
    try:
        if name in HERE:
            return COMMANDS[name](**arguments), []
        given = {key: value for key, value in arguments.items() if key not in ("desktop", "save")}
        path = output_file(arguments["save"]) if arguments.get("save") else None
        answer = ask(arguments["desktop"], name, {**given, "save": True} if path else given, path)
        return answer["text"], answer["pictures"]
    except FileNotFoundError as error:
        if error.filename != "docker":
            raise
        raise Problem("docker is not installed or not on PATH. deskbox runs each desktop as a container.") from None


def parameters(function: Callable[..., Any]) -> list[tuple[str, Any, str, Any]]:
    """(name, type, description, default) for each parameter of a command."""
    out = []
    for p in inspect.signature(function).parameters.values():
        kind, about = get_args(p.annotation)[:2] if get_origin(p.annotation) is Annotated else (p.annotation, "")
        out.append((p.name, kind, about, p.default))
    return out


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
    pictures, failed = list[str](), False
    try:
        check(name, arguments)
        text, pictures = perform(name, arguments)
    except Problem as problem:
        text, pictures, failed = str(problem), problem.pictures, True
    except Exception as error:  # a bug in one call must not end the desktops of the others
        text, failed = f"{type(error).__name__}: {error}", True
    content = [{"type": "text", "text": text}]
    content += [{"type": "image", "data": picture, "mimeType": "image/png"} for picture in pictures]
    return {"content": content, **({"isError": True} if failed else {})}


class Cancellation:
    """Lets the client end a running call."""

    def __init__(self) -> None:
        self.thread = threading.local()
        self.asked: set[Any] = set()
        self.stops: dict[Any, Callable[[], Any]] = {}

    def on_cancel(self, stop: Callable[[], Any]) -> None:
        if (request := getattr(self.thread, "request", None)) is not None:
            self.stops[request] = stop
            if request in self.asked:
                stop()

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
            lost.add(str(arguments.get("desktop", "")))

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
                sub.add_argument(f"--{param.replace('_', '-')}", action="store_true", help=about,
                                 default=argparse.SUPPRESS)
            elif get_origin(kind) is list:
                sub.add_argument(f"--{param.replace('_', '-')}", action="append", help=about,
                                 metavar=param.upper(), default=argparse.SUPPRESS)
            else:
                sub.add_argument(f"--{param.replace('_', '-')}", type=int if kind is int else str, help=about,
                                 choices=get_args(kind) or None, default=argparse.SUPPRESS)
    about_mcp = "Serve the commands as MCP tools over stdio. Desktops end when the client disconnects or dies."
    commands.add_parser("mcp", help=about_mcp, description=about_mcp)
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
    print(perform(name, args)[0])


def main() -> None:
    try:
        run()
    except Problem as problem:
        sys.exit(f"deskbox: {problem}")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
