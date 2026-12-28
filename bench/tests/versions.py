"""Each version of deskbox inside a running trial, with a scripted API instead of a model: the desktop and the server are
the version that the arm names, the model is sent every tool text complete, and the sign-in does not reach the desktop.
Needs Docker, and builds the images on first use.

    python3 -m unittest -v bench/tests/versions.py
"""

import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
sys.dont_write_bytecode = True

import agent  # noqa: E402
from arms import REPO, git, load_arm  # noqa: E402
from claude_code import KEY, fake_api  # noqa: E402
from desktop import Box  # noqa: E402

COMMITS = {"deskbox-020": "68f217678b09e2fc5fb318529ddd9bf585dd7384",
           "deskbox-040": "a7bfd43a86c008c0fdee4b8b7de3ef5df654f686"}


class Versions(unittest.TestCase):
    def check(self, name: str) -> None:
        def source(path: str) -> str:
            """A file of deskbox as this version should have it."""
            if name == "checkout":
                return (REPO / "src/deskbox" / path).read_text()
            return git("show", f"{COMMITS[name]}:src/deskbox/{path}") + "\n"

        arm = load_arm(name)
        self.assertEqual(Path(arm.cli.__file__).read_text(), source("cli.py"))
        out = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, out)
        with fake_api("done", out / "request.json"):
            box = Box(arm)
            self.addCleanup(box.down)
            task = types.SimpleNamespace(prompt=lambda _: "look", SECONDS=60)
            row = agent.run_agent(task, {}, arm, box, out)
        self.assertEqual((row["claim"], row["ended"]), ("done", "agent"))
        self.assertTrue(list((out / "shots").iterdir()), "the tool see returned a screenshot")
        inside = "presskey" if name == "deskbox-020" else "grab"  # a program of the image, new since 0.3.0
        self.assertEqual(box.sh(f"cat /usr/local/bin/{inside}").stdout.decode(), source(f"image/{inside}"))
        about = subprocess.run(["docker", "inspect", box.container], check=True, capture_output=True).stdout
        self.assertNotIn(KEY.encode(), about + box.sh("cat /proc/*/environ 2>/dev/null", check=False).stdout)
        sent = {t["name"].removeprefix("mcp__desktop__"): t
                for t in json.loads((out / "request.json").read_text())["tools"]}
        self.assertEqual(set(sent), set(arm.tools))
        for tool, shown in sent.items():  # with every paragraph
            self.assertEqual(shown["description"], inspect.cleandoc(arm.cli.COMMANDS[tool].__doc__ or ""), tool)

    def test_deskbox_020(self) -> None:
        self.check("deskbox-020")

    def test_deskbox_040(self) -> None:
        self.check("deskbox-040")

    def test_checkout(self) -> None:
        self.check("checkout")


if __name__ == "__main__":
    unittest.main()
