"""Two trials that need the same thing at the same moment, as the two arms of a pair do. No Docker and no model.

    python3 -m unittest -v bench/tests/test_reading.py
"""

import concurrent.futures
import errno
import functools
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "tasks")]
sys.dont_write_bytecode = True

import arms  # noqa: E402
import reading  # noqa: E402


class SameMoment(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, self.cache)
        for module in (arms, reading):
            patched = mock.patch.object(module, "CACHE", self.cache)
            patched.start()
            self.addCleanup(patched.stop)

    def twice(self, act: Any) -> list[Any]:
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            return [done.result() for done in [pool.submit(act) for _ in range(2)]]

    def taken(self, error: int, both: threading.Barrier) -> Any:
        """A folder that is there and not empty gives this error. Which one it is depends on the file system. Neither of
        the two moves its folder before the other wants to."""
        rename, one_by_one = Path.rename, threading.Lock()

        def renamed(path: Path, target: Path) -> Any:
            both.wait()
            with one_by_one:
                if target.is_dir() and any(target.iterdir()):
                    raise OSError(error, os.strerror(error), str(path), None, str(target))
                return rename(path, target)

        return mock.patch.object(Path, "rename", renamed)

    def rendering(self) -> Any:
        """A stand-in for Docker."""
        def docker(command: list[str], **_: Any) -> Any:
            out = Path(next(word for word in command if word.endswith(":/out")).removesuffix(":/out"))
            (out / "picture").write_bytes(b"rendered")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        return mock.patch.object(reading.subprocess, "run", side_effect=docker)

    def test_both_arms_render_the_same_files(self) -> None:
        for error in (errno.ENOTEMPTY, errno.EEXIST):
            with (self.subTest(os.strerror(error)), mock.patch.object(reading, "reader", lambda: ("image", b"id")),
                  self.taken(error, threading.Barrier(2, timeout=20)), self.rendering() as docker):
                render = functools.partial(reading.contained, "render", {"a": str(error).encode()})
                self.assertEqual(self.twice(render), [{"picture": b"rendered"}] * 2)
                self.assertEqual(render(), {"picture": b"rendered"})
                self.assertEqual(docker.call_count, 2, "the third time comes from the kept folder")
                self.assertEqual([p.name for p in (self.cache / "read").glob("tmp*")], [])

    def test_another_error_still_stops_the_setup(self) -> None:
        (self.cache / "a").mkdir()
        (self.cache / "file").write_text("x")
        with self.assertRaises(NotADirectoryError):
            arms.moved_in(self.cache / "a", self.cache / "file")
        with self.assertRaises(FileNotFoundError):
            arms.moved_in(self.cache / "gone", self.cache / "b")

    def test_two_suites_freeze_the_same_source(self) -> None:
        for error in (errno.ENOTEMPTY, errno.EEXIST):
            with (self.subTest(os.strerror(error)), self.taken(error, threading.Barrier(2, timeout=20)),
                  mock.patch.object(arms, "git", lambda *_: "x")):
                one, other = self.twice(lambda: arms.frozen({"path": "."}))
                self.assertEqual(one, other)
                self.assertEqual(list(self.cache.iterdir()), [one[0]])
                shutil.rmtree(one[0])

    def test_only_one_trial_builds_the_image_of_the_readers(self) -> None:
        def load_arm(name: str) -> Any:
            time.sleep(0.2)
            return types.SimpleNamespace(image="image", versions={"image": "id"})

        self.addCleanup(reading.reader.cache_clear)
        reading.reader.cache_clear()
        with mock.patch.object(reading, "load_arm", side_effect=load_arm) as loaded, self.rendering():
            self.twice(lambda: reading.contained("render", {"a": str(threading.get_ident()).encode()}))
        self.assertEqual(loaded.call_count, 1)

    def test_an_image_that_another_suite_has_just_built_is_fine(self) -> None:
        for there in (True, False):
            looks = iter((False, there))

            def docker(command: list[str], check: bool = False, looks: Any = looks, **_: Any) -> Any:
                done = subprocess.CompletedProcess(command, int(command[1] == "build" or not next(looks)))
                if check:
                    done.check_returncode()
                return done

            with self.subTest(there), mock.patch.object(arms.subprocess, "run", docker):
                if there:
                    self.assertEqual(arms.built("deskbench:x", "."), "deskbench:x")
                else:
                    self.assertRaises(subprocess.CalledProcessError, arms.built, "deskbench:x", ".")


if __name__ == "__main__":
    unittest.main()
