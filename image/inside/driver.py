"""Cua Driver, which reads windows and their controls and sends most input."""
import json
import subprocess
from typing import Any

from answer import Problem


def output_of(*command: str, stdin: bytes = b"") -> bytes:
    done = subprocess.run(command, input=stdin, capture_output=True)
    if done.returncode:
        raise Problem((done.stderr + done.stdout).decode(errors="replace").strip() or f"{command[0]} failed")
    return done.stdout


def call(tool: str, **arguments: Any) -> dict[str, Any]:
    """Calls one tool of Cua Driver."""
    try:
        out = output_of("cua-driver", "call", tool, stdin=json.dumps(arguments).encode())
    except Problem as problem:
        try:
            raise Problem(json.loads(str(problem))["refusal"]["message"]) from None
        except (ValueError, KeyError):
            raise problem from None
    result: dict[str, Any] = json.loads(out)
    if result.get("effect") == "refused":
        raise Problem(result.get("summary") or json.dumps(result))
    return result


def windows() -> list[dict[str, Any]]:
    """Open windows, front first."""
    return sorted(call("list_windows")["windows"], key=lambda w: -w["z_index"])


def describe(window: dict[str, Any]) -> str:
    text = "{window_id} {title!r} {width}x{height} at {x},{y}".format(**window)
    return text if window["is_on_screen"] else text + " (minimised)"


def with_keyboard() -> int:
    """The window that has the keyboard, as X says, or 0."""
    return int(output_of("xprop", "-root", "_NET_ACTIVE_WINDOW").split()[-1], 0)
