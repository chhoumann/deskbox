"""The tasks without a desktop: an empty end state fails, the scans can be read, and other ways, right and wrong, to write
a formula. No Docker and no model.

    python3 -m unittest -v bench/tests/test_tasks.py
"""

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

import grade  # noqa: E402
import prove  # noqa: E402
import run  # noqa: E402

tasks = run.load_tasks("all")
task = tasks["office"]
import fixtures  # noqa: E402  (beside the tasks, which are loaded by now)
import numpy as np  # noqa: E402
from PIL import Image, ImageFilter, ImageFont  # noqa: E402

PHOTOS = run.TASKS / "photos"


class Tasks(unittest.TestCase):
    def test_a_desktop_on_which_nothing_was_done_fails(self) -> None:
        self.assertEqual(len(tasks), 6)
        for name, one in tasks.items():
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="bench-test-") as empty:
                one.CONTAINED = False  # there is nothing of an agent's in it, and no Docker needed
                params = json.loads(json.dumps(one.params(1)))  # as a verifier gets them from the trial's folder
                self.assertTrue(one.prompt(params))
                graded = grade.grade(one, run.judge(one, params, Path(empty)), [])
                self.assertEqual(graded["grade"], "Fail")
                self.assertLess(graded["score"], 0.2)


class Console(unittest.TestCase):
    def test_a_seed_on_which_every_request_is_a_good_one_can_be_set_up(self) -> None:
        console = tasks["console"]
        for seed in (72, 232):
            with self.subTest(seed):
                p = console.params(seed)
                self.assertTrue(console.prompt(p))
                live = console.workspaces(p)[f"{p['company']} Production"]
                codes = [console.decision(p, live, request)[1] for request in live["requests"]]
                self.assertEqual((codes.count("NOT-SIGNED"), codes.count("FORM-DIFFERS")), (1, 4))

    def test_a_wrong_state_is_left_out_only_where_the_seed_has_no_such_case(self) -> None:
        for seed, left_out in ((1, []), (41, []), (211, ["a request without two-step sign-in was approved"])):
            with self.subTest(seed):
                wrong = tasks["console"].wrong(tasks["console"].params(seed))
                self.assertEqual([label for label, damage in wrong.items() if damage is None], left_out)


class Proof(unittest.TestCase):
    def prove(self, wrong: dict[str, Any]) -> dict[str, Any]:
        """A made-up task whose end state is one file. Right is "right", and a wrong state writes what it is given."""
        made_up = types.SimpleNamespace(
            PARTS=("A",), RESULTS={}, params=lambda seed: {}, setup=lambda p, box: None, solve=lambda p, d: None,
            wrong=lambda p: wrong)

        def save(task: Any, p: Any, box: Any, end: Path) -> None:
            end.mkdir()
            (end / "file").write_text("right" if end.name == "solved" else "")

        def judge(task: Any, p: Any, end: Path) -> list[dict[str, Any]]:
            return [{"check": "A: x", "ok": (end / "file").read_text() == "right", "detail": ""}]

        with (tempfile.TemporaryDirectory(prefix="bench-test-") as folder, mock.patch.object(prove, "Box"),
              mock.patch.object(prove, "Driver"), mock.patch.object(prove.run, "save", save),
              mock.patch.object(prove.run, "judge", judge), mock.patch.object(prove.breach, "foreign", lambda *_: [])):
            return prove.prove("x", made_up, 1, None, Path(folder) / "x")  # type: ignore[no-any-return]

    def test_a_wrong_state_that_a_seed_does_not_have_is_named_and_counts_for_nothing(self) -> None:
        def writes(text: str) -> Any:
            return lambda end: (end / "file").write_text(text)

        def broken(end: Path) -> None:
            raise StopIteration

        three = {name: writes("wrong") for name in "abc"}
        row = self.prove({**three, "d": None})
        self.assertEqual((row["ok"], row["driver_error"], len(row["wrong"]), row["not_in_this_seed"]), (True, "", 3, ["d"]))
        for name, wrong in {"only two are left": {"a": three["a"], "b": three["b"], "c": None},
                            "one is not caught": {**three, "d": writes("right"), "e": None},
                            "one cannot be made": {**three, "d": broken, "e": None}}.items():
            with self.subTest(name):
                self.assertFalse(self.prove(wrong)["ok"])


class Photos(unittest.TestCase):
    def test_the_graded_outline_is_the_edge_that_the_photo_shows(self) -> None:
        """All the way round, half-way between the colour of the wall and that of the product. The rows near the ground are
        left out, where the product's dark shadow touches it."""
        steps = np.arange(-7, 7.1, 0.25)  # along the normal, in pixels, outside is positive
        for kind, ground in (("kettle", 805), ("lamp", 880), ("radio", 780)):
            alpha = Image.open(PHOTOS / f"{kind}-alpha.png").convert("L")
            photo = np.asarray(Image.open(PHOTOS / f"{kind}.jpg").convert("RGB"), float)
            down, right = np.gradient(np.asarray(alpha.filter(ImageFilter.GaussianBlur(3)), float))
            solid = np.asarray(alpha) > 127
            inner = np.logical_and.reduce([np.roll(solid, way, (0, 1)) for way in ((0, 1), (0, -1), (1, 0), (-1, 0))])
            off = []
            for y, x in np.argwhere(solid & ~inner):
                slope = -np.array([down[y, x], right[y, x]]) / np.hypot(down[y, x], right[y, x])
                places = np.array([[y], [x]]) + slope[:, None] * steps
                (r, c), (v, u) = np.floor(places).astype(int), places % 1
                upper = photo[r, c] * (1 - u)[:, None] + photo[r, c + 1] * u[:, None]
                lower = photo[r + 1, c] * (1 - u)[:, None] + photo[r + 1, c + 1] * u[:, None]
                line = upper * (1 - v)[:, None] + lower * v[:, None]
                line -= np.median(line[steps > 4], 0)  # the wall
                colour = max(line[(steps >= -3) & (steps <= -0.5)], key=np.linalg.norm)
                if y < ground and np.linalg.norm(colour) > 20:
                    share = line @ colour / (colour @ colour)
                    off.append(np.abs(steps[1:][(share[:-1] >= 0.5) & (share[1:] < 0.5)]).min(initial=9))
            with self.subTest(kind):
                self.assertGreater(len(off), 1500)
                self.assertLess(np.mean(np.array(off) > 1.5), 0.01, "the share of the outline that is elsewhere")


class Office(unittest.TestCase):
    def test_a_scan_shows_every_letter(self) -> None:
        for seed in range(950, 960):
            p = task.params(seed)
            for i in p["scans"][:3]:
                task.invoice_pdf(p, i)  # asserts it for each text
        paper = fixtures.Paper(1)
        paper.page()
        with (mock.patch.object(fixtures, "letters", lambda size, _: ImageFont.load_default(size)),
              self.assertRaisesRegex(AssertionError, "no shape for {'Ø'}")):
            paper.text(10, 10, "Ørsund")

    def test_a_number_that_was_typed_into_a_formula(self) -> None:
        for right in ('=SUMIFS([$Expenses.$G$2:.$G$143];[$Expenses.$A$2:.$A$143];">="&DATE(2026;7;1);[.$A4])',
                      "=ROUND([.B4]*1;2)", "=SUM([.B4:.D4])", "=VLOOKUP([.A4];[$Budget.$A$2:.$D$6];2;0)",
                      "=SUMPRODUCT((MONTH([$Expenses.$A$2:.$A$400])=7+0)*[$Expenses.$G$2:.$G$400])", "=[.F4]-[.E4]"):
            self.assertFalse(task.holds_a_number(right), right)
        for wrong in ("=123.45+0*[$Expenses.G2]", "=19+[$Expenses.G2]*0", "=1234.5", "=[.B4]+0.01"):
            self.assertTrue(task.holds_a_number(wrong), wrong)


if __name__ == "__main__":
    unittest.main()
