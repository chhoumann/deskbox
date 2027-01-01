"""How the suite talks to deskbox, and what it adds for the scripts of an agent. No desktop and no model.

    python3 -m unittest -v bench/tests/test_deskbox.py
"""

import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.dont_write_bytecode = True

import arms  # noqa: E402
import audit  # noqa: E402
import deskbox  # noqa: E402
import suite  # noqa: E402
from desktop import Box, Infra  # noqa: E402
from tasklib import Driver  # noqa: E402

SEEN = """Windows, front first:
6291458 "It's \\"new\\"\\n - Editor" 640x480 at -5,20
8388610 'Other' 1280x773 at 1,22 (minimised)
Controls of "It's \\"new\\"\\n - Editor":
frame "Editor"  @ 315 260
   push button "Save  @ 1 2"  @ 100 200
   menu item "Close"  (covered by another window)
(3 more not in view, such as closed menus: see all, or find)
"""


class Commands(unittest.TestCase):
    def box(self, program: list[str]) -> Any:
        box = Box.__new__(Box)  # without a desktop
        box.program, box.id = program, "abc123"
        return box

    def test_what_see_prints_is_read(self) -> None:
        asked = []
        box = types.SimpleNamespace(id="abc123", command=lambda *words, **options: asked.append((words, options)) or SEEN)
        windows, rows = Driver(box).see()
        self.assertEqual([(w["window_id"], w["title"], w["x"], w["y"], w["width"], w["height"]) for w in windows],
                         [(6291458, 'It\'s "new"\n - Editor', -5, 20, 640, 480), (8388610, "Other", 1, 22, 1280, 773)])
        self.assertEqual(rows, [('frame "Editor"', 315, 260), ('   push button "Save  @ 1 2"', 100, 200)])
        self.assertEqual(asked, [(("see",), {})])

    def test_words_can_look_like_options(self) -> None:
        box = self.box(["echo"])
        self.assertEqual(box.command("type", "--save x"), "type abc123 -- --save x\n")
        self.assertEqual(box.command("see", still=True, wait_seconds=3), "see --still --wait-seconds 3 abc123\n")
        with mock.patch.object(deskbox, "run") as run:
            Driver(box).click((1.4, 2), hold=["ctrl", "alt"])
        self.assertEqual(" ".join(run.call_args.args[1:]),
                         "click --button left --count 1 --hold ctrl --hold alt abc123 -- 1 2")

    def test_what_deskbox_refuses_is_a_problem(self) -> None:
        with self.assertRaisesRegex(deskbox.Problem, "^no such desktop$"):
            self.box([sys.executable, "-c", "import sys; sys.exit('no such desktop')"]).command("see")


class Server(unittest.TestCase):
    def test_it_ends_with_all_that_it_still_says_and_can_be_closed_again(self) -> None:
        talks = ("import json, sys\n"
                 "for line in sys.stdin:\n"
                 "    if 'id' in json.loads(line): print(json.dumps({'id': json.loads(line)['id'], 'result': {}}), flush=True)\n"
                 "for i in range(5000): print(json.dumps({'method': 'x' * 100}))\n")
        server = deskbox.Server([sys.executable, "-c", talks])
        for _ in range(2):
            server.close()
            self.assertEqual(server.process.returncode, 0)

    def test_ctrl_c_in_the_terminal_of_the_suite_does_not_reach_it(self) -> None:
        server = deskbox.Server([sys.executable, str(HERE / "fake_mcp.py")], errors=subprocess.DEVNULL)
        self.addCleanup(server.close)
        self.assertNotEqual(os.getpgid(server.process.pid), os.getpgid(0))


    def test_a_program_that_ends_at_once_is_a_desktop_that_did_not_start(self) -> None:
        for code in ("import sys; sys.exit(1)", "print('no JSON')"):
            arm = arms.Arm("x", "", {}, [], "", {}, "", program=[sys.executable, "-c", code])
            with self.subTest(code), mock.patch.object(deskbox.threading, "excepthook"), self.assertRaisesRegex(
                    Infra, "the desktop did not start: .*The MCP server has ended"):
                Box(arm)


class Source(unittest.TestCase):
    def test_a_mistake_in_the_source_of_an_arm_is_told_in_one_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bench-test-") as folder:
            for source, told in (({"path": f"{folder}/none"}, f"The folder of {folder}/x.json does not exist: {folder}/none"),
                                 ({"pth": "."}, f"deskbox of {folder}/x.json has pth. It takes git, or path, or release"),
                                 ({"release": "https://x"}, f"deskbox of {folder}/x.json has release. It takes git")):
                (Path(folder) / "x.json").write_text(json.dumps({"name": "x", "deskbox": source}))
                with self.subTest(source):
                    self.assertEqual(sum(line.startswith(told) for line in suite.missing(f"{folder}/x.json")), 1)

    def test_an_arm_with_its_own_source_gets_no_image_of_the_arm_that_it_extends(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bench-test-") as folder, mock.patch.multiple(
                arms, frozen=lambda source: (Path(folder), "my commit"), program_of=lambda tree: ["my program"],
                released=lambda source: Path("the release"), image_for=lambda tree: "my image",
                with_programs=lambda under: under), mock.patch.object(
                arms.subprocess, "run", return_value=types.SimpleNamespace(stdout="id")):
            mine = Path(folder) / "mine.json"
            for source, program, image in (({"git": "my-branch"}, "my program", "my image"), (None, "the release", None)):
                mine.write_text(json.dumps({"name": "mine", "extends": "deskbox-050", **(
                    {"deskbox": source} if source else {})}))
                arm = arms.load_arm(str(mine))
                self.assertEqual(arm.program, [program])
                if image:
                    self.assertEqual(arm.image, image)
                else:
                    self.assertRegex(arm.image, "^ghcr.io/chhoumann/deskbox@sha256:")


class Audit(unittest.TestCase):
    """The added lines, on a stand-in for the code of deskbox."""

    HANDS = """
from typing import Any
class Hands:
    def __init__(self): self._held = {}
    def _log(self, text): pass
    def type(self, text): self._log(text); self._enter(text)
    def _enter(self, text): pass
    def key(self, *keys): self._log("")
    def key_down(self, key): self._log("")
    def fill_field(self, text): self.key("ctrl+a"); self._log(text); self._enter(text)
class x11:
    display = None
    class x11:
        XkbKeycodeToKeysym = staticmethod(lambda display, code, group, shifted: code - 32 * shifted)
    combination_codes = staticmethod(lambda key: [{"shift": 1, "ctrl": 2, "alt": 3, "super": 4}.get(k) or ord(k)
                                                  for k in key.split("+")])
"""
    OLD = HANDS.replace("self._log(text); self._enter(text)\n    def _enter(self, text): pass", "self._log(text)"
                        ).replace("self._held = {}", "self._held = {}; self._keys = x11")

    def typed(self, source: str, use: str) -> tuple[list[str] | None, int]:
        with tempfile.TemporaryDirectory(prefix="bench-test-") as folder:
            log = Path(folder) / "log"
            code = source.replace(audit.LOG, str(log)) + f"\nhands = Hands()\n{use}\n"
            subprocess.run([sys.executable, "-c", code], check=True)
            done = subprocess.CompletedProcess([], 0, log.read_bytes() if log.exists() else b"")
            with mock.patch.object(audit.subprocess, "run", return_value=done):
                return audit.read("abc123", {})

    def test_every_text_is_written_down_once(self) -> None:
        new = f"{self.HANDS}{audit.AUDIT}Hands = Audited\n"
        old = audit.audited(f"{self.OLD}\ndef run_script(code, seconds):\n    pass\n")
        for source in (new, old):
            self.assertEqual(self.typed(source, "hands.type('ab'); hands.key('shift+c', 'ctrl+d'); hands.key_down('e')"),
                             (["ab", "C", "e"], 3))
            self.assertEqual(self.typed(source, ""), ([], 0))
        self.assertEqual(self.typed(new, "hands.fill_field('xy')"), (["xy"], 2))

    def test_a_desktop_that_does_not_tell_is_no_desktop_without_inputs(self) -> None:
        for said, typed in ((b"", None), (b"Cannot connect to the Docker daemon at tcp://127.0.0.1:1.", None),
                            (b"Error response from daemon: No such container: deskbox-abc123", [])):
            done = subprocess.CompletedProcess([], 1, b"", said)
            with self.subTest(said), mock.patch.object(audit.subprocess, "run", return_value=done):
                self.assertEqual(audit.read("abc123", {}), (typed, 0))

    def test_a_version_that_keeps_its_code_elsewhere_does_not_start_unaudited(self) -> None:
        def here(command: list[str], **options: Any) -> Any:  # what docker exec would run in the desktop
            return subprocess_run(["sh", "-c", command[-1]] if command[1] == "exec" else ["true"], **options)

        subprocess_run, arm = subprocess.run, arms.Arm("x", "", {}, [], "", {}, "", hands=True)
        for source, starts in ((None, False), ("class Fingers:\n    pass\n", False), ("class Hands:\n    pass\n", True)):
            with self.subTest(source), tempfile.TemporaryDirectory(prefix="bench-test-") as folder, mock.patch.object(
                    audit, "HANDS", Path(folder) / "hands.py"), mock.patch.object(deskbox, "Server"), mock.patch.object(
                    subprocess, "run", side_effect=here):
                if source:
                    audit.HANDS.write_text(source)
                if starts:
                    Box(arm)
                    self.assertTrue(audit.HANDS.read_text().endswith("Hands = Audited\n"))
                else:
                    with self.assertRaisesRegex(Infra, str(audit.HANDS)):
                        Box(arm)

    def test_a_log_that_breaks_off_does_not_pass_for_no_inputs(self) -> None:
        for log in (b'1\n"abc', b'"a"\n"\xc3', b'"a"\n\x00\x00'):
            done = subprocess.CompletedProcess([], 0, log)
            with self.subTest(log), mock.patch.object(audit.subprocess, "run", return_value=done):
                self.assertEqual(audit.read("abc123", {}), (None, 0))


if __name__ == "__main__":
    unittest.main()
