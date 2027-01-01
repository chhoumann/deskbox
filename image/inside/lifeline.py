"""inside VERSION: does one thing in the desktop for deskbox on the host. ../PROTOCOL.md describes requests and answers.

The work happens in a process of its own. This one watches over it for as long as the host waits for the answer. If the
host closes stdin before that, the call was cancelled or the caller is gone: then the work ends at once, however busy it
is, and no key or mouse button stays down."""
import binascii
import contextlib
import importlib
import json
import os
import select
import signal
import sys
from collections.abc import Callable
from typing import Any

import x11
from answer import SEEN, Answer, Problem

LEASE = "/tmp/lease"  # touched while somebody uses the desktop: see ../desktop
# The function of each tool. Only its module is loaded, because every call starts this program again. So this module
# does without pathlib and base64 too, which take 7 ms.
TOOLS = {"launch": "apps.launch", "exec": "apps.run", "focus": "apps.focus", "see": "see.see",
         "click": "act.click", "type": "act.write", "key": "act.key", "scroll": "act.scroll", "drag": "act.drag",
         "move": "act.move", "script": "script.script", "record": "watch.record", "view": "watch.view"}


def reply(work: Callable[[], str | Answer]) -> None:
    """Does the work and writes its answer."""
    failed = False
    try:
        result = work()
        answer = result if isinstance(result, Answer) else Answer(result)
    except Problem as problem:
        answer, failed = problem.answer, True
    except Exception as error:  # a bug, or a text that no program can be given
        answer, failed = Answer(f"{type(error).__name__}: {error}"), True
    pictures = [binascii.b2a_base64(picture, newline=False).decode() for picture in answer.pictures]
    line = {"text": answer.text, "failed": failed, "pictures": pictures, **answer.viewer}
    sys.stdout.buffer.write(json.dumps(line).encode() + b"\n" + answer.file)
    sys.stdout.flush()


def touch() -> None:
    os.close(os.open(LEASE, os.O_CREAT | os.O_WRONLY, 0o644))
    os.utime(LEASE)


def others() -> list[int]:
    """The other processes of this session, which has all that this call started. Only what asked for a session of its
    own is not in it, such as an app, or a server that was started with setsid."""
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit() and int(name) != os.getpid():
            # It can have ended, and its name is cut after 15 bytes, which can be inside a letter.
            with contextlib.suppress(OSError), open(f"/proc/{name}/stat", errors="replace") as stat:
                state, _, _, session = stat.read().rpartition(") ")[2].split()[:4]
                if int(session) == os.getsid(0) and state != "Z":
                    found.append(int(name))
    return found


def main() -> None:
    if sys.argv[1:] != [os.environ["DESKBOX_VERSION"]]:
        sys.exit("This desktop is from another version of deskbox.")
    request: dict[str, Any] = json.loads(sys.stdin.buffer.readline())
    tool, arguments, client = request["tool"], request["arguments"], request.get("client", "")
    module, _, function = TOOLS.get(tool, "").partition(".")
    shows = module in ("see", "script")  # pictures
    acts = module in ("act", "script")  # the others leave alone what a person or another call holds down meanwhile
    if shows:
        arguments["client"] = client
    if request.get("lost"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(SEEN + client)

    def work() -> str | Answer:
        if not module:
            raise Problem(f"Unknown tool {tool!r}")
        result: str | Answer = getattr(importlib.import_module(module), function)(**arguments)
        return result

    def killed() -> Answer:
        text = f"The {tool} was killed: it took all memory, or hung in one step until its time was over."
        shown = importlib.import_module("pictures").with_changes(text, client) if shows else Answer(text)
        raise Problem(shown.text, shown.pictures)

    touch()
    x11.line_up()
    if acts or shows:  # not for exec, which can then still tell why the screen crashed
        x11.connect()
    before = x11.down() if acts else (set[int](), set[int]())
    answered, cancelled = False, False
    worker = os.fork()
    if not worker:
        if acts or shows:
            x11.connect()
        reply(work)
        os._exit(0)  # without taking the interpreter apart, which takes a few ms
    try:  # whatever goes wrong here, nothing may go on without somebody who watches over it
        ended = os.pidfd_open(worker)
        while not (ready := select.select([ended, sys.stdin], [], [], 1)[0]):
            touch()
        cancelled = ended not in ready
        answered = not cancelled and os.waitpid(worker, 0)[1] == 0
    finally:
        while not answered and (rest := others()):  # again, because one can start another meanwhile
            for process in rest:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process, signal.SIGKILL)  # the service of Cua Driver stops when the one who asked is gone
        if acts:
            with x11.alone():
                x11.release(before)
            with contextlib.suppress(FileNotFoundError):  # a screen that it was still writing
                os.unlink(f"{x11.BEFORE}-{worker}")
    if cancelled:
        sys.exit("The call was cancelled.")
    if not answered:
        reply(killed)
