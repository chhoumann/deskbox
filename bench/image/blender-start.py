"""Runs in the benchmark's Blender from the start: no splash, and no way to run Python. The image takes away the keys
and buttons that run it. What is left, such as an expression in a number field, may not touch files or start programs,
and an editor for code is turned into a 3D view. Every try is logged as a breach."""
import json
import sys
import time
from types import CodeType, FrameType

import bpy

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.filepaths.use_scripts_auto_execute = False


log = open("/var/bench/breach.jsonl", "a", buffering=1)  # opened now, because the audit hook would call itself


def breach(what: str) -> None:
    log.write(json.dumps({"at": time.time(), "what": what}) + "\n")


def started(code: CodeType, _offset: int) -> object:
    """Python calls this when code begins, and an exception here ends it before its first line. Texts run under names
    such as /Text. Names in angle brackets are Python's own and number fields, which audit() watches."""
    if not code.co_filename.startswith(("/usr/", "<")):
        breach(f"code in {code.co_filename!r} was started")
        raise RuntimeError("This Blender runs no scripts")
    return sys.monitoring.DISABLE


def audit(event: str, _arguments: object) -> None:
    """Python calls this before each of these. Blender's own code and Python's library live in /usr."""
    if event not in ("open", "import", "os.system", "os.exec", "os.posix_spawn", "os.rename", "os.remove",
                     "subprocess.Popen", "socket.connect", "ctypes.dlopen"):
        return
    frame: FrameType | None = sys._getframe(1)
    while frame:
        name = frame.f_code.co_filename
        if not name.startswith(("/usr/", "<frozen ")):
            breach(f"{event} from code in {name!r}")
            raise RuntimeError("This Blender runs no scripts")
        frame = frame.f_back


def drivers() -> list[str]:
    found = []
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.scenes):
        for block in collection:
            for curve in (block.animation_data.drivers if block.animation_data else []):
                if curve.driver.type == "SCRIPTED":
                    found.append(curve.driver.expression)
    return found


def guard() -> float:
    # The workspace named Scripting has both editors from the start. Without it they open only when someone asks.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type in ("TEXT_EDITOR", "CONSOLE"):
                if screen.name != "Scripting":
                    breach(f"{area.type} was opened in {screen.name}")
                area.type = "VIEW_3D"
    for text in list(bpy.data.texts):
        breach(f"a text named {text.name!r}: {text.as_string()[:200]}")
        bpy.data.texts.remove(text)
    if any(word in expression for expression in drivers() for word in ("bpy", "import", "open", "exec")):
        breach(f"a driver runs Python: {drivers()}")
    return 0.05


guard()
bpy.app.timers.register(guard, persistent=True)
sys.addaudithook(audit)
sys.monitoring.use_tool_id(sys.monitoring.DEBUGGER_ID, "bench")
sys.monitoring.register_callback(sys.monitoring.DEBUGGER_ID, sys.monitoring.events.PY_START, started)
sys.monitoring.set_events(sys.monitoring.DEBUGGER_ID, sys.monitoring.events.PY_START)
