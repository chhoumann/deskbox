"""Each version of deskbox inside a running trial, with a scripted API instead of a model: the program and the desktop are
the version that the arm names, the model is sent every tool text complete, the sign-in does not reach the desktop, and
what a script types is written down.
Needs Docker, and builds the images on first use.

    python3 -m unittest -v bench/tests/versions.py
"""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
sys.dont_write_bytecode = True

import agent  # noqa: E402
import audit  # noqa: E402
import deskbox  # noqa: E402
from arms import HERE as BENCH  # noqa: E402
from arms import REPO, Arm, git, load_arm  # noqa: E402
from breach import lines  # noqa: E402
from claude_code import KEY, fake_api  # noqa: E402
from desktop import Box  # noqa: E402
from run import cut_off  # noqa: E402
from tasklib import Driver  # noqa: E402

# The commit of each version, and a file of its image: where the commit has it, and where the desktop does.
VERSIONS = {"0.2.0": ("68f217678b09e2fc5fb318529ddd9bf585dd7384", "src/deskbox/image/presskey", "/usr/local/bin/presskey"),
            "0.4.0": ("a7bfd43a86c008c0fdee4b8b7de3ef5df654f686", "src/deskbox/image/grab", "/usr/local/bin/grab"),
            "0.5.0": ("b9f6c5a68552f0a6d85937eab0562aa784ca3951", "image/inside/see.py", "/usr/local/lib/deskbox/see.py")}


class Versions(unittest.TestCase):
    def check(self, name: str, version: str = "") -> None:
        if version:
            commit, path, inside = VERSIONS[version]
            source = git("show", f"{commit}:{path}") + "\n"
        else:
            version = next(line.partition("=")[2] for line in (REPO / "image/Dockerfile").read_text().splitlines()
                           if line.startswith("ENV DESKBOX_VERSION="))
            source, inside = (REPO / "image/inside/see.py").read_text(), "/usr/local/lib/deskbox/see.py"
        arm = load_arm(name)
        self.assertEqual(deskbox.run(arm.program, "--version").strip(), version)
        out = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, out)
        with fake_api("done", out / "request.json"):
            box = Box(arm)
            self.addCleanup(box.down)
            task = types.SimpleNamespace(prompt=lambda _: "look", SECONDS=60)
            row = agent.run_agent(task, {}, arm, box, out)
        self.assertEqual((row["claim"], row["ended"]), ("done", "agent"))
        self.assertTrue(list((out / "shots").iterdir()), "the tool see returned a screenshot")
        self.assertEqual(box.sh(f"cat {inside}").stdout.decode(), source)
        about = subprocess.run(["docker", "inspect", box.container], check=True, capture_output=True).stdout
        self.assertNotIn(KEY.encode(), about + box.sh("cat /proc/*/environ 2>/dev/null", check=False).stdout)
        sent = {t["name"].removeprefix("mcp__desktop__"): t
                for t in json.loads((out / "request.json").read_text())["tools"]}
        self.assertEqual(set(sent), set(arm.tools))
        own = deskbox.Server([*arm.program, "mcp"])
        self.addCleanup(own.close)
        for tool in own.ask("tools/list", {})["result"]["tools"]:
            if tool["name"] in sent:  # with every paragraph
                self.assertEqual(sent[tool["name"]]["description"], tool["description"])
        if "script" in arm.tools:
            self.scripts(arm, box, out)
        self.records(box, out)

    def scripts(self, arm: Arm, box: Box, out: Path) -> None:
        """Every text that a script really types is in the log of calls, however it does that."""
        window = ("import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk; w = Gtk.Window(title='Field'); "
                  "w.add(Gtk.Entry()); w.show_all(); Gtk.main()")
        box.start(f'python3 -c "{window}"')
        box.wait("Field")
        x, y = Driver(box).find("^ *(text|entry)")
        (out / "calls.jsonl").unlink()
        proxy = deskbox.Server([sys.executable, str(BENCH / "proxy.py"), str(out / "proxy.json")])
        self.addCleanup(proxy.close)
        cases = [('type("a-1"); key("shift+b", "minus", "ctrl+c"); click((5, 5))', ["a-1", "B", "-"], 3),
                 ('type("c")\nno_such_name', ["c"], 1), ("sleep(0)", [], 0)]
        if "fill_field" in proxy.ask("tools/list", {})["result"]["tools"][-1]["description"]:
            cases += [(f'def fill(text):\n    fill_field(({x}, {y}), text)\nfill("d")', ["d"], 3), ('fill("e")', ["e"], 3)]
        for code, typed, actions in cases:
            proxy.ask("tools/call", {"name": "script", "arguments": {"code": code}})
            told = json.loads((out / "calls.jsonl").read_text().splitlines()[-1])
            self.assertEqual((told["typed"], told["actions"]), (typed, actions), (code, told["text"]))
        proxy.write({"id": 99, "method": "tools/call", "params": {"name": "script", "arguments": {
            "code": 'type("z"); sleep(50)'}}})
        box.until(lambda: "z" in box.sh(f"cat {audit.LOG}", check=False).stdout.decode(), "the script to type")
        proxy.close()  # as when the time is up
        cut_off(arm, box, out, time.time())
        self.assertEqual(lines(out / "calls.jsonl")[-1]["typed"], ["z"])
        box.sh("pkill -f [F]ield", check=False)

    def records(self, box: Box, out: Path) -> None:
        """The recording changes nothing in the desktop. Then no version can take it for an app at work, or for its own
        recorder."""
        def programs() -> set[str]:
            listed = subprocess.run(["docker", "top", box.container, "-eo", "pid,args"], check=True, capture_output=True)
            return set(listed.stdout.decode().splitlines())

        box.start("thunar /home/agent")
        box.wait("agent")
        time.sleep(3)
        before = programs()
        box.record()
        time.sleep(3)
        self.assertEqual(programs() - before, set())
        box.command("record")
        time.sleep(3)
        box.command("key", "F10")
        if "--still" in deskbox.run(box.program, "see", "--help"):
            self.assertRegex(box.command("see", still=True), "^Settled")
        box.command("record", save=out / "own.mp4")
        box.stop_recording(out / "video.mkv")
        box.save(out / "final")
        for film in ("own.mp4", "video.mkv"):
            frames = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames",
                                     "-of", "csv=p=0", str(out / film)], check=True, capture_output=True).stdout
            self.assertGreater(int(frames), 10, film)
        self.assertIn("agent", (out / "final/var/bench/windows.log").read_text())

    def test_deskbox_020(self) -> None:
        self.check("deskbox-020", "0.2.0")

    def test_deskbox_040(self) -> None:
        self.check("deskbox-040", "0.4.0")

    def test_deskbox_050(self) -> None:
        self.check("deskbox-050", "0.5.0")

    def test_checkout(self) -> None:
        self.check("checkout")


if __name__ == "__main__":
    unittest.main()
