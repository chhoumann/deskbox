"""The server between the agent and an arm, with a scripted arm. No Docker and no model.

    python3 -m unittest -v bench/tests/test_proxy.py
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Proxy(unittest.TestCase):
    def test_every_picture_that_the_agent_saw_is_kept(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bench-test-") as folder:
            out = Path(folder)
            (out / "proxy.json").write_text(json.dumps({
                "out": folder, "desktop": "x", "tools": {"see": {}}, "environment": dict(os.environ),
                "command": [sys.executable, str(HERE / "fake_mcp.py"), "pictures"]}))
            with subprocess.Popen([sys.executable, str(HERE.parent / "proxy.py"), str(out / "proxy.json")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proxy:
                assert proxy.stdin and proxy.stdout
                for number in (1, 2):
                    print(json.dumps({"id": number, "method": "tools/call", "params": {"name": "see"}}),
                          file=proxy.stdin, flush=True)
                    self.assertEqual(len(json.loads(proxy.stdout.readline())["result"]["content"]), 4)
            self.assertEqual({file.name: file.read_text() for file in (out / "shots").iterdir()}, {
                "0001.png": "1.1", "0001-2.png": "1.2", "0001-3.png": "1.3",
                "0002.png": "2.1", "0002-2.png": "2.2", "0002-3.png": "2.3"})


if __name__ == "__main__":
    unittest.main()
