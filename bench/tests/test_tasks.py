"""The tasks without a desktop: an empty end state fails, the scans can be read, and other ways, right and wrong, to write
a formula. No Docker and no model.

    python3 -m unittest -v bench/tests/test_tasks.py
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

import grade  # noqa: E402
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
