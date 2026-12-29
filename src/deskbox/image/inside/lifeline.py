"""inside VERSION: does one thing in the desktop for deskbox on the host. ../PROTOCOL.md describes requests and answers.

The work happens in a process of its own. This one watches over it for as long as the host waits for the answer. If the
host closes stdin before that, the call was cancelled or the caller is gone: then the work ends at once, however busy it
is, and no key or mouse button stays down."""
import binascii
import importlib
import json
import os
import select
import signal
import sys
from collections.abc import Callable
from typing import Any

import x11
from answer import Answer, Problem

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


def main() -> None:
    if sys.argv[1:] != [os.environ["DESKBOX_VERSION"]]:
        sys.exit("This desktop is from another version of deskbox.")
    request: dict[str, Any] = json.loads(sys.stdin.buffer.readline())
    tool, arguments, client = request["tool"], request["arguments"], request.get("client", "")
    module, _, function = TOOLS[tool].partition(".")
    if module in ("see", "script"):  # those that show pictures
        arguments["client"] = client
    acts = module in ("act", "script")  # the others leave alone what a person or another call holds down meanwhile

    def work() -> str | Answer:
        result: str | Answer = getattr(importlib.import_module(module), function)(**arguments)
        return result

    def killed() -> Answer:
        x11.connect()
        shown = importlib.import_module("pictures").with_changes(
            f"The {tool} was killed: it took all memory, or hung in one step until its time was over.", client)
        raise Problem(shown.text, shown.pictures)

    if acts:
        x11.connect()
        before = x11.down()
    worker = os.fork()
    if not worker:
        os.setpgid(0, 0)
        x11.connect()
        reply(work)
        os._exit(0)  # without taking the interpreter apart, which takes a few ms
    os.setpgid(worker, worker)  # here too, because it can be cancelled before it has done so itself
    ended, ready = os.pidfd_open(worker), list[Any]()
    while not ready:
        os.utime(LEASE)
        ready = select.select([ended, sys.stdin], [], [], 1)[0]
    cancelled = ended not in ready
    if cancelled:
        os.killpg(worker, signal.SIGKILL)  # the service of Cua Driver stops too when the command that asked is gone
    _, status = os.waitpid(worker, 0)
    if acts:
        x11.release(before)
    if cancelled:
        sys.exit("The call was cancelled.")
    if status:  # it gave no answer
        reply(killed)
