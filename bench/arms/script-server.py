#!/usr/bin/env python3
"""script-server.py CLI DESKTOP: deskbox's MCP server for an arm with the `script` tool. It adds two things that the
harness needs. The harness starts the desktop, so the server is told which one it is, for calls without an id. And it
reports every text and key that a script really sent as _meta.typed, for the search for ways around the programs."""
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path

LOG = "/tmp/script-inputs"
AUDIT = f'''
class Audited(Hands):
    """Writes each input down before it is sent, so that a script that is killed leaves its record too."""

    def _note(self, *items: Any) -> None:
        with open("{LOG}", "a") as file:
            file.write("".join(json.dumps(item) + "\\n" for item in items))

    def _log(self, text: str) -> None:
        self._note(1)
        super()._log(text)

    def _characters(self, keys: Any) -> list[str]:
        """What these keys type, from the key codes: shift+a, minus and a held Shift give characters too."""
        code_of = self._keys.combination_codes
        shift, others = code_of("shift")[0], {{code_of(name)[0] for name in ("ctrl", "alt", "super")}}
        held = {{code for codes in self._held.values() for code in codes}}
        out = []
        for key in keys:  # an unknown name stops the script here, before anything is reported or sent
            codes = set(code_of(key)) | held
            for code in set(code_of(key)) - {{shift}}:
                keysym = self._keys.x11.XkbKeycodeToKeysym(self._keys.display, code, 0, int(shift in codes))
                if 0xffaa <= keysym <= 0xffb9:  # the number pad
                    keysym -= 0xff80
                if not codes & others and (0x20 <= keysym <= 0xff or keysym > 0x1000000):
                    out.append(chr(keysym - 0x1000000 if keysym > 0x1000000 else keysym))
        return out

    def type(self, text: str) -> None:
        self._note(text)
        super().type(text)

    def key(self, *keys: str) -> None:
        self._note(*self._characters(keys))
        super().key(*keys)

    def key_down(self, key: str) -> None:
        self._note(*self._characters([key]))
        super().key_down(key)


Hands = Audited


'''
sys.dont_write_bytecode = True
cli, desktop = Path(sys.argv[1]), sys.argv[2]
source = cli.read_text()
at = source.index("def run_script(")
patched, text = cli.with_name(f"{cli.stem}-audited.py"), source[:at] + AUDIT.lstrip("\n") + source[at:]
if not patched.exists() or patched.read_text() != text:  # trials start side by side: swap it in whole
    fresh = patched.with_suffix(f".{os.getpid()}")
    fresh.write_text(text)
    fresh.replace(patched)
loader = importlib.machinery.SourceFileLoader("deskbox", str(patched))
spec = importlib.util.spec_from_file_location("deskbox", patched, loader=loader)
box = importlib.util.module_from_spec(spec)  # script reads its __file__
loader.exec_module(box)
plain = box.call


def call(name, arguments):
    result = plain(name, arguments)
    if name == "script":
        result["_meta"] = {"typed": [], "actions": 0}
        try:
            lines = box.inside(desktop, "sh", "-c", f"cat {LOG} 2>/dev/null; rm -f {LOG}").decode().splitlines()
        except Exception:
            if desktop in box.running():
                del result["_meta"]  # inputs that cannot be read must not pass for no inputs
            return result
        items = [json.loads(line) for line in lines]
        result["_meta"] = {"typed": [i for i in items if isinstance(i, str)], "actions": items.count(1)}
    return result


box.call = call
box.held = lambda: [desktop]
box.mcp()
