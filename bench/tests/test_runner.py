"""The runner with a stand-in for trials: what is run again, what is not, and what the scorecard says. No Docker and no
model.

    python3 -m unittest -v bench/tests/test_runner.py
"""

import json
import shutil
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

BENCH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BENCH))
sys.dont_write_bytecode = True

import agent  # noqa: E402
import arms  # noqa: E402
import desktop  # noqa: E402
import eye  # noqa: E402
import report  # noqa: E402
import run  # noqa: E402
import video  # noqa: E402


def fake_row(arm: str, task: str, seed: int, grade: str = "Pass", **more: Any) -> dict[str, Any]:
    numbers = dict.fromkeys(("agent_seconds", "tool_calls", "actions", "scripts", "compactions", "cost_usd"), 1)
    return {"arm": arm, "task": task, "seed": seed, "grade": grade, "pass": grade == "Pass", "score": 1.0,
            "parts": {"A": 1.0}, "stalled": 0.02, "ended": "agent", "together": "", "breaches": [], "checks": [],
            "use": {"label": "x", "quote": ""}, **numbers, **more}


class Sweep(unittest.TestCase):
    """Four tasks, two seeds and two arms: 16 trials."""

    def setUp(self) -> None:
        self.out = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, self.out)
        self.addCleanup(run.stopping.clear)
        self.started: list[tuple[str, str, int]] = []
        self.marks = {"A": "a1", "B": "b1"}
        self.trouble: Any = lambda *_: None
        self.trial: Any = self.made_up

    def made_up(self, arm: Any, name: str, task: Any, seed: int, out: Path, group: Any) -> dict[str, Any]:
        out.mkdir(parents=True)
        self.started.append((arm.name, name, seed))
        try:
            self.trouble(arm.name, name, seed)
        except Exception:
            group.barrier.abort()  # as a real trial does, so that the other arm need not wait
            raise
        row = fake_row(arm.name, name, seed, together=group.id if group.ready() else "")
        (out / "result.json").write_text(json.dumps(row))
        return row

    def sweep(self, desktops: int = 4) -> str:
        """Runs what is left and returns the scorecard."""
        run.stopping.clear()
        tasks = {f"x{i}": types.SimpleNamespace(FINGERPRINT="t", RESULTS={}, PARTS=("x",)) for i in range(4)}
        both = {name: arms.Arm(name, "", {}, [], "", {}, mark) for name, mark in self.marks.items()}
        with mock.patch.multiple(run, trial=self.trial, free_gb=lambda: 99.0):
            run.sweep(both, tasks, [1, 2], desktops, self.out)
        cells = [run.cell(self.out, a, n, t, seed) for n, t in tasks.items() for a in both.values() for seed in (1, 2)]
        report.scorecard(cells, self.out)
        return (self.out / "scorecard.md").read_text()

    def test_what_has_a_result_does_not_run_again_and_a_changed_arm_does(self) -> None:
        text = self.sweep()
        self.assertEqual(len(self.started), 16)
        self.assertIn("| x0 | 1 | Pass | Pass | 1.00 | 1.00 | 1.00 |", text, "both ran at the same moment")
        self.sweep()
        self.assertEqual(len(self.started), 16)
        self.marks["B"] = "b2"
        text = self.sweep()
        self.assertEqual([a for a, *_ in self.started[16:]], ["B"] * 8)
        self.assertIn("| B | 8 | 8 |", text, "the older results of B are not in it")
        self.assertIn("| x0 | 1 | Pass | Pass | 1.00 | 1.00 | - |", text, "they did not run side by side")

    def test_a_trial_that_the_infrastructure_breaks_is_tried_three_times_and_named(self) -> None:
        def trouble(arm: str, name: str, seed: int) -> None:
            if arm == "B" and name == "x1":
                raise desktop.Infra("waited 60 s for x")

        self.trouble = trouble
        text = self.sweep()
        self.assertEqual(self.started.count(("B", "x1", 1)), 3)
        self.assertEqual(self.started.count(("A", "x1", 1)), 1, "its partner keeps its result")
        self.assertEqual(len(list(self.out.glob("x1/s1/B@*/attempt-*/infra.json"))), 3)
        self.assertIn("| B | 6 | 6 |", text, "it counts nowhere")
        self.assertRegex(text, r"- x1/s1/B@\w+: waited 60 s for x")
        self.trouble, before = lambda *_: None, len(self.started)
        self.sweep()
        self.assertEqual(sorted(self.started[before:]), [("B", "x1", 1), ("B", "x1", 2)], "the next start goes on")

    def test_a_usage_limit_stops_the_sweep_and_the_next_start_goes_on(self) -> None:
        def trouble(*_: Any) -> None:
            raise agent.Refused("API: usage limit")

        self.trouble = trouble
        for _ in range(4):
            before = len(self.started)
            self.sweep(desktops=1)
            self.assertTrue(run.stopping.is_set())
            self.assertEqual(len(self.started), before + 1)
        self.trouble = lambda *_: None
        self.assertNotIn("Runs without a result", self.sweep())

    def test_an_end_state_that_could_not_be_judged_is_judged_later_without_a_new_run(self) -> None:
        """Of one run, the first four looks at the end state fail: three in the first start, one in the second."""
        looks = [4]

        def judge(task: Any, params: Any, end: Path) -> list[dict[str, Any]]:
            if "/x1/s1/A@" in str(end) and looks[0]:
                looks[0] -= 1
                raise desktop.Infra("reading was stopped (124)")
            return [{"check": "x", "ok": True, "detail": ""}]

        def trial(arm: Any, name: str, task: Any, seed: int, out: Path, group: Any) -> dict[str, Any]:
            out.mkdir(parents=True)
            self.started.append((arm.name, name, seed))
            for file in ("params", "infra"):
                (out / f"{file}.json").write_text("{}")
            (out / "unjudged.json").write_text(json.dumps(fake_row(arm.name, name, seed)))
            return run.conclude(arm, task, out)

        self.trial = trial
        with mock.patch.object(run, "judge", judge), mock.patch.multiple(
                run.breach, scan=lambda _: [], foreign=lambda *_: [], writers=lambda *_: {}):
            self.assertIn("ended, and not judged yet: reading was stopped (124)", self.sweep())
            self.assertEqual((len(self.started), looks[0]), (16, 1))
            self.assertNotIn("Runs without a result", self.sweep())
        self.assertEqual((len(self.started), looks[0]), (16, 0), "the agent must not run again")

    def test_an_arm_without_tools_is_stopped_after_two_tries(self) -> None:
        def trouble(arm: str, *_: Any) -> None:
            if arm == "B":
                raise agent.NoTools("no tools")

        self.trouble = trouble
        self.sweep(desktops=1)
        self.assertEqual([a for a, *_ in self.started].count("B"), 2)
        self.assertEqual([a for a, *_ in self.started].count("A"), 8)


class Stopping(unittest.TestCase):
    def test_one_signal_ends_a_running_suite_at_once(self) -> None:
        """While the main thread waits for trials that would go on, and be tried again."""
        code = ("import sys, time, types; sys.path.insert(0, sys.argv[1]); import run, pathlib\n"
                "def trial(*a): print('begun', flush=True); time.sleep(60)\n"
                "run.trial, run.free_gb = trial, lambda: 99.0; run.end_at_a_signal()\n"
                "arm = types.SimpleNamespace(name='A', fingerprint='a')\n"
                "run.sweep({'A': arm}, {'x': types.SimpleNamespace(FINGERPRINT='x')}, [1, 2], 2, pathlib.Path(sys.argv[2]))")
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(number), tempfile.TemporaryDirectory(prefix="bench-test-") as out:
                child = subprocess.Popen([sys.executable, "-c", code, str(BENCH), out], stdout=subprocess.PIPE, text=True)
                assert child.stdout
                while "begun" not in child.stdout.readline():
                    self.assertIsNone(child.poll())
                child.send_signal(number)
                self.assertEqual(child.wait(5), 128 + number)
                self.assertIn("The same command goes on from here.", child.stdout.read())
                child.stdout.close()

    def test_a_signal_during_a_print_ends_it_too(self) -> None:
        """Such as a second signal, while the first is being answered."""
        code = ("import io, signal, sys; sys.path.insert(0, sys.argv[1]); import run\n"
                "class Screen(io.RawIOBase):\n"
                "    def writable(self): return True\n"
                "    def write(self, _): signal.raise_signal(signal.SIGTERM)\n"
                "run.end_at_a_signal(); sys.stdout = io.TextIOWrapper(io.BufferedWriter(Screen())); print('x', flush=True)")
        ended = subprocess.run([sys.executable, "-c", code, str(BENCH)], capture_output=True, text=True)
        self.assertEqual((ended.returncode, ended.stdout.strip()),
                         (128 + signal.SIGTERM, "Stopped. The same command goes on from here."), ended.stderr[-300:])


class AfterTheTrials(unittest.TestCase):
    def test_what_fails_there_is_named_and_stops_nothing(self) -> None:
        tasks = {"x": types.SimpleNamespace(LOOK={"picture": "/home/agent/a.png", "rubric": "Subject: x"})}
        trials = []
        for _ in range(2):
            trials.append(trial := Path(tempfile.mkdtemp(prefix="bench-test-")))
            self.addCleanup(shutil.rmtree, trial)
            (trial / "final/home/agent").mkdir(parents=True)
            (trial / "final/home/agent/a.png").write_bytes(b"x")
            (trial / "result.json").write_text(json.dumps({"task": "x", "recording_began": 0}))
            (trial / "prompt.txt").write_text("make x\n\n# Tools\nnone")
            (trial / "video.mkv").write_bytes(b"")
        for trouble in (KeyError("points"), TypeError("no JSON"), desktop.Infra("Docker does not answer")):
            with self.subTest(trouble), mock.patch.multiple(eye, viewable=lambda _: b"x",
                                                            judge=mock.Mock(side_effect=trouble)):
                self.assertEqual(len(eye.judge_all(trials, tasks)), 2)
        skipped = video.make_all(trials, tasks)
        self.assertEqual(len(skipped), 4)
        report.scorecard([], trials[0], skipped)
        self.assertIn("No highlight video", (trials[0] / "scorecard.md").read_text())


class CutOff(unittest.TestCase):
    def test_a_script_that_still_ran_when_the_agent_was_stopped_is_logged_with_what_it_typed(self) -> None:
        arm = arms.Arm("x", "", {"see": {}, "run": {"script": "code"}}, [], "", {}, "")
        for read, typed in (((["/var/bench"], 1), ["/var/bench"]), ((None, 0), None), (([], 2), []), (([], 0), "nothing")):
            with self.subTest(read), tempfile.TemporaryDirectory(prefix="bench-test-") as folder, mock.patch.object(
                    run.audit, "read", return_value=read):
                out = Path(folder)
                (out / "calls.jsonl").write_text('{"n": 1}\n')
                run.cut_off(arm, types.SimpleNamespace(id="abc123"), out, 5.0)
                calls = run.breach.lines(out / "calls.jsonl")[1:]
                self.assertEqual([(c["n"], c["tool"], c["typed"]) for c in calls],
                                 [] if typed == "nothing" else [(2, "run", typed)])
                self.assertEqual(sum(c["actions"] for c in calls), read[1])


class Judging(unittest.TestCase):
    def look(self, error: Exception) -> Any:
        def verify(*_: Any) -> None:
            raise error
        return run.judge(types.SimpleNamespace(verify=verify), {}, Path("/"))

    def test_a_reader_that_was_stopped_says_nothing_about_the_agent(self) -> None:
        with self.assertRaises(desktop.Infra):
            self.look(desktop.Infra("reading was stopped (124)"))
        self.assertFalse(self.look(ValueError("not a zip file"))[0]["ok"], "a file that cannot be read still fails")

    def test_what_a_failed_request_to_the_api_says(self) -> None:
        for status in (401, 404, 429, 500, 529):
            self.assertTrue(agent.from_outside({"api_error_status": status}), status)
        for status in (400, 413):  # too long a context or a refused picture can come from the arm
            self.assertFalse(agent.from_outside({"api_error_status": status}), status)


if __name__ == "__main__":
    unittest.main()
