"""Tools that start programs and choose windows."""
import os
import select
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

import driver
import x11
from answer import Problem

LAUNCH_SECONDS = 60  # generous: an AppImage unpacks itself before it starts
PIPE_BYTES = 1 << 20  # the most that Linux lets a pipe hold for a program without privileges
# How long and how much exec still reads after the command has ended. docker exec waits for 2 seconds too. Without the
# other limit, a program like yes would fill the memory in that time.
LAST_SECONDS, LAST_BYTES = 2.0, 64 << 20


def session_of(pid: int) -> int:
    try:
        return os.getsid(pid)
    except ProcessLookupError:  # it has ended
        return 0


def exit_code(returned: int) -> int:
    """As a shell tells it, also for a program that a signal ended."""
    return returned if returned >= 0 else 128 - returned


def launch(command: list[str]) -> str:
    before = {w["window_id"] for w in driver.windows()}
    log = Path(f"/tmp/app-{os.urandom(3).hex()}.log")
    with log.open("wb") as output:
        app = subprocess.Popen(["sh", "-c", '"$@"', "sh", *command], stdin=subprocess.DEVNULL, stdout=output,
                               stderr=subprocess.STDOUT, start_new_session=True)
    said = f"App output: {log} (read it with exec)"

    def tail() -> str:
        return driver.output_of("tail", "-n", "20", str(log)).decode(errors="replace")

    def elsewhere(state: str, hint: str, kind: str, windows: list[dict[str, Any]]) -> str:
        listed = "\n".join(map(driver.describe, windows)) or "(none)"
        return f"The command {state} and opened no window of its own. {hint} {kind}:\n{listed}\n{said}"

    ended = 0.0
    new: list[dict[str, Any]] = []
    deadline = time.monotonic() + LAUNCH_SECONDS
    while time.monotonic() < deadline:
        new = [w for w in driver.windows() if w["window_id"] not in before]
        code = app.poll()
        if own := [w for w in new if session_of(w["pid"]) == app.pid]:
            return "\n".join([*(f"Opened {driver.describe(w)}" for w in own), said])
        if code:
            raise Problem(f"{shlex.join(command)} exited with code {exit_code(code)} before opening a window:\n"
                          + tail())
        if code == 0:  # handed over to another process, often the app that is already running
            ended = ended or time.monotonic()
            if new or time.monotonic() - ended > 5:
                return elsewhere("ended with code 0", "If the app was already open, it probably used that window.",
                                 *(("New windows", new) if new else ("Windows now", driver.windows())))
        time.sleep(0.2)
    if new:  # a wrapper that started the app in a session of its own, or another app
        return elsewhere("is still running", "It may have started these through another process.", "New windows", new)
    raise Problem(f"The command is running but opened no window in {LAUNCH_SECONDS} seconds. "
                  f"Output so far ({log}):\n{tail()}")


def run(command: list[str]) -> str:
    """Waits for the command itself, and not for programs that it leaves running, such as a server or xclip. These can
    hold its output open. A file would not end that way either, but `>/dev/stderr` in a command would empty it."""
    child = subprocess.Popen(["sh", "-c", 'exec "$@"', "sh", *command], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, process_group=0)
    assert child.stdout
    pipe, ended, output = child.stdout.fileno(), os.pidfd_open(child.pid), bytearray()

    def read() -> bool:
        """Takes what is there, and says whether more can come."""
        part = os.read(pipe, PIPE_BYTES)
        output.extend(part)
        return bool(part)

    is_open = True
    while is_open and ended not in select.select([pipe, ended], [], [])[0]:
        is_open = read()
    # The command has ended, but not always what it wrote through, such as the sort in `> >(sort)`.
    until, enough = time.monotonic() + LAST_SECONDS, len(output) + LAST_BYTES
    while is_open and len(output) < enough and select.select([pipe], [], [], max(0, until - time.monotonic()))[0]:
        is_open = read()
    if is_open:  # somebody has to go on reading, or what still runs would end or stop at its next word
        subprocess.Popen(["cat"], stdin=child.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    code, said = child.wait(), output.decode(errors="replace").rstrip("\n")
    if code:
        raise Problem(f"{said}\n(exit code {exit_code(code)})".lstrip("\n"))
    return said


@x11.alone()
def focus(window: int) -> str:
    for candidate in driver.windows():
        if candidate["window_id"] == window:
            try:
                driver.call("bring_to_front", pid=candidate["pid"], window_id=window)
            except Problem:  # also raised when an app (Qt) is slow to answer a ping, so ask the window manager
                if driver.with_keyboard() != window:
                    raise
            return f"Front window: {driver.describe(candidate)}"
    raise Problem(f"No window {window}. Run see for the current ids.")
