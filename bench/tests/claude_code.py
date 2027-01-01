"""The agent on a scripted API and MCP server: which endings count, what the model is sent, and where the sign-in goes.
No desktop and no model. Fetches Claude Code once, about 100 MB.

    python3 -m unittest -v bench/tests/claude_code.py
"""

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.dont_write_bytecode = True

import agent  # noqa: E402
import arms  # noqa: E402
import desktop  # noqa: E402

KEY = "sk-secret-of-the-test"


@contextlib.contextmanager
def fake_api(scenario: str, dump: Path) -> Iterator[None]:
    """Claude Code signs in with KEY at a scripted API as long as this lasts."""
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    api = subprocess.Popen([sys.executable, str(HERE / "fake_api.py"), str(port), scenario],
                           env={**os.environ, "FAKE_API_DUMP": str(dump)})
    try:
        while True:
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
                break
        with mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}", "ANTHROPIC_API_KEY": KEY}):
            yield
    finally:
        api.kill()
        api.wait()


class Endings(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, self.folder)

    def drive(self, scenario: str, seconds: int = 60, command: list[str] | None = None) -> dict[str, Any]:
        self.out = Path(tempfile.mkdtemp(dir=self.folder))
        arm = arms.Arm("fake", "", {"see": {"actions": 0}},
                       command or [sys.executable, str(HERE / "fake_mcp.py"), scenario], "", {}, "x")
        task = types.SimpleNamespace(prompt=lambda _: "look", SECONDS=seconds)
        with fake_api(scenario, self.folder / "request.json"):
            return agent.run_agent(task, {}, arm, types.SimpleNamespace(id="aaaaaa"), self.out)  # type: ignore[arg-type]

    def test_an_api_that_fails_is_infrastructure_and_does_not_use_up_the_time(self) -> None:
        with mock.patch.object(agent, "OUTAGE_SECONDS", 12), self.assertRaises(desktop.Infra) as caught:
            self.drive("limit", seconds=5)  # the wall limit is shorter than the outage
        self.assertIn("no answer for 12 s", str(caught.exception))
        self.assertIsInstance(caught.exception, agent.Refused, "a usage limit must stop the suite")

    def test_a_short_api_failure_is_taken_off_the_clock(self) -> None:
        row = self.drive("blip")
        self.assertEqual((row["claim"], row["ended"], row["api_retries"]), ("done", "agent", 1))
        self.assertGreater(row["api_lost_seconds"], 0.3)

    def test_a_server_that_does_not_start_is_infrastructure(self) -> None:
        with self.assertRaises(agent.NoTools):
            self.drive("done", command=["false"])

    def test_what_the_arm_can_cause_counts(self) -> None:
        for scenario, ending in {"overflow": "API refused", "bigreq": "API refused", "badreq": "API refused",
                                 "refusal": "model refusal", "maxtok": "API refused", "die": "agent"}.items():
            with self.subTest(scenario):
                self.assertIn(ending, self.drive(scenario)["ended"])

    def test_tokens_of_a_trial_that_is_cut_off(self) -> None:
        row = self.drive("endless", seconds=4)
        self.assertEqual(row["ended"], "wall time")
        self.assertGreaterEqual(row["output_tokens"], 100 * (row["messages"] - 1))

    def test_the_model_gets_the_task_and_nothing_of_the_host(self) -> None:
        self.drive("done")
        request = json.loads((self.folder / "request.json").read_text())
        self.assertEqual((request["model"], request["output_config"]["effort"]), (agent.MODEL, agent.EFFORT))
        self.assertEqual([t["name"] for t in request["tools"]], ["mcp__desktop__see"])
        self.assertEqual(request["system"][-1]["text"], agent.SYSTEM)
        first = request["messages"][0]["content"]
        text = first if isinstance(first, str) else "".join(part["text"] for part in first)
        self.assertEqual(text, (self.out / "prompt.txt").read_text())

    def test_the_sign_in_reaches_neither_the_server_nor_the_results(self) -> None:
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": KEY, "ANTHROPIC_AUTH_TOKEN": KEY}):
            self.drive("done")
        self.assertIn('"PATH"', (self.out / "server.log").read_text(), "the server writes down its environment")
        files = [p for p in self.out.rglob("*") if p.is_file()]
        self.assertGreater(len(files), 5)
        self.assertEqual([p.name for p in files if KEY.encode() in p.read_bytes()], [])


if __name__ == "__main__":
    unittest.main()
