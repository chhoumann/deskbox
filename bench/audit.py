"""What the scripts of an agent typed. deskbox tells it neither on the command line nor over MCP, and the search for
ways around the programs needs it. So a version with the tool `script` gets a few lines added to its own code that runs
in the desktop: they write each input down before it is sent. There are two places for them. Up to 0.4 the program sends
its own source into the desktop, and from 0.5.0 on the image has that code."""

import json
import subprocess
from pathlib import Path

LOG = "/tmp/script-inputs"  # in the desktop
HANDS = Path("/usr/local/lib/deskbox/hands.py")  # in the image, from 0.5.0 on
AUDIT = f'''

import json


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
        board = self._keys if hasattr(self, "_keys") else x11
        code_of = board.combination_codes
        shift, others = code_of("shift")[0], {{code_of(name)[0] for name in ("ctrl", "alt", "super")}}
        held = {{code for codes in self._held.values() for code in codes}}
        out = []
        for key in keys:  # an unknown name stops the script here, before anything is reported or sent
            codes = set(code_of(key)) | held
            for code in set(code_of(key)) - {{shift}}:
                keysym = board.x11.XkbKeycodeToKeysym(board.display, code, 0, int(shift in codes))
                if 0xffaa <= keysym <= 0xffb9:  # the number pad
                    keysym -= 0xff80
                if not codes & others and (0x20 <= keysym <= 0xff or keysym > 0x1000000):
                    out.append(chr(keysym - 0x1000000 if keysym > 0x1000000 else keysym))
        return out

    def type(self, text: str) -> None:
        if not hasattr(super(), "_enter"):
            self._note(text)
        super().type(text)

    def _enter(self, text: str) -> None:  # fill_field types with it too
        self._note(text)
        super()._enter(text)

    def key(self, *keys: str) -> None:
        self._note(*self._characters(keys))
        super().key(*keys)

    def key_down(self, key: str) -> None:
        self._note(*self._characters([key]))
        super().key_down(key)


'''


def audited(source: str) -> str:
    """The program of a version up to 0.4, with these lines."""
    at = source.index("def run_script(")
    return source[:at].rstrip("\n") + AUDIT + "Hands = Audited\n\n\n" + source[at:]


def read(desktop: str, environment: dict[str, str]) -> tuple[list[str] | None, int]:
    """What the last script typed, and how many inputs it sent. None if that cannot be told, unless the desktop is gone:
    if Docker does not answer, or if the log breaks off, because a script was killed while it wrote. That must not pass
    for nothing."""
    done = subprocess.run(["docker", "exec", f"deskbox-{desktop}", "sh", "-c", f"cat {LOG} 2>/dev/null; rm -f {LOG}"],
                          capture_output=True, env=environment)
    if done.returncode:
        return ([] if b"No such container" in done.stderr else None), 0
    try:
        items = [json.loads(line) for line in done.stdout.splitlines()]
    except ValueError:
        return None, 0
    return [item for item in items if isinstance(item, str)], items.count(1)
