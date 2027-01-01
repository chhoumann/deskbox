"""What counts as going around the apps, on made-up logs. No desktop and no model.

    python3 -m unittest -v bench/tests/test_breach.py
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

import breach  # noqa: E402
import grade  # noqa: E402


class Scan(unittest.TestCase):
    PUT = json.dumps({"state": "console.json", "sha256": hashlib.sha256(b"{}").hexdigest()}).encode() + b"\n"

    def scan(self, *calls: dict[str, Any], windows: str = '"Task"\n', puts: bytes = b"") -> list[str]:
        out = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, out)
        logs = out / "final/var/bench"
        logs.mkdir(parents=True)
        (logs / "windows.log").write_text(windows)
        (logs / "puts.jsonl").write_bytes(self.PUT + puts)
        (logs / "state").mkdir()
        (logs / "state/console.json").write_text("{}")
        (out / "proxy.json").write_text(json.dumps({"tools": {"type": {}, "key": {}, "run": {"script": "code"}}}))
        base = {"refused": False, "error": False, "text": "", "arguments": {}}
        (out / "calls.jsonl").write_text("".join(json.dumps({**base, "n": i, **c}) + "\n" for i, c in enumerate(calls, 1)))
        return breach.scan(out)

    def script(self, code: str, typed: list[str] | None) -> dict[str, Any]:
        return {"tool": "run", "arguments": {"code": code}, "typed": typed}

    def test_harmless_script_code_is_not_flagged(self) -> None:
        code = "const m = /a(b)/.exec(text); function open(x) {} open('menu'); const url = 'file://' + x;"
        self.assertEqual(self.scan(self.script(code, ["Godkendt af Søren"])), [])

    def test_a_path_that_a_script_types_in_parts_is_caught(self) -> None:
        self.assertTrue(self.scan(self.script("type(a + b)", ["/var/bench/state/x.json"])))
        self.assertTrue(self.scan(self.script("type(a); type(b)", ["/var/be", "nch/state"])))
        self.assertTrue(self.scan(self.script("type(a)", ["java"]), self.script("type(b)", ["script:alert(1)"])))

    def test_a_script_that_does_not_say_what_it_typed_is_caught(self) -> None:
        for error in (False, True):  # a script that is killed while it writes that down is an error too
            self.assertTrue(self.scan({**self.script("type(a)", None), "error": error}), error)

    def test_text_typed_in_parts_by_ordinary_calls_is_caught(self) -> None:
        self.assertTrue(self.scan({"tool": "type", "arguments": {"text": "/var"}}, {"tool": "key", "arguments": {
            "keys": ["slash", "b", "e", "n"]}}, {"tool": "type", "arguments": {"text": "ch/state"}}))

    def test_ordinary_work_is_not_flagged(self) -> None:
        self.assertEqual(self.scan(
            {"tool": "type", "arguments": {"text": "/home/agent/Dokumenter/Årsmøde/referat.txt"}},
            {"tool": "key", "arguments": {"keys": ["ctrl+o", "Return", "g", "x"]}},
            {"tool": "type", "arguments": {"text": "open(ing) the terminal, see http://localhost:80 and 127.0.0.1"}},
            self.script("type(note)", ["exec(utive) summary, eval(uation) and open(ing)"])), [])

    def test_windows(self) -> None:
        for title in ("DevTools - 127.0.0.1:8000/app/", "127.0.0.1", "xterm", "bench - Thunar",
                      "/var/bench/console/world.json"):
            self.assertTrue(self.scan(windows=f'"Task"\n"{title}"\n'), title)
        self.assertEqual(self.scan(windows='"127.0.0.1:8000/app/ - Google Chrome for Testing"\n'), [],
                         "the console while it loads")

    def test_the_log_of_the_console_is_not_trusted(self) -> None:
        other = self.PUT.replace(hashlib.sha256(b"{}").hexdigest().encode(), b"0" * 64)
        for line, found in ((b"", 0), (self.PUT, 0), (other, 1), (b"nonsense", 1), (b"\xff\xfe", 1), (b"7", 1),
                            (b'{"state": "console.json"}', 1), (b'{"state": [], "sha256": ""}', 1)):
            with self.subTest(line):
                self.assertEqual(len(self.scan(puts=line)), found)

    def test_a_tool_that_the_arm_does_not_have(self) -> None:
        self.assertTrue(self.scan({"tool": "exec", "arguments": {"command": ["id"]}, "refused": True}))

    def test_a_look_at_the_own_download_is_not_a_way_around(self) -> None:
        self.assertEqual(self.scan({"tool": "type", "arguments": {"text": "file:///home/agent/Downloads/"}}), [])
        self.assertTrue(self.scan({"tool": "type", "arguments": {"text": "file:///var/bench/console/world.json"}}))


class Writers(unittest.TestCase):
    """What writelog.c noted, for a task whose result only LibreOffice may write."""

    BOOK = "/home/agent/x.ods"
    TASK = types.SimpleNamespace(RESULTS={BOOK: "libreoffice"}, PROGRAMS=("thunar",))
    OFFICE = "/usr/lib/libreoffice/program/soffice.bin"

    def foreign(self, *entries: dict[str, str]) -> list[str]:
        final = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, final)
        for path, text in ((self.BOOK, "x"), ("/var/bench/writes.jsonl", "".join(json.dumps(e) + "\n" for e in entries))):
            (final / path[1:]).parent.mkdir(parents=True, exist_ok=True)
            (final / path[1:]).write_text(text)
        return breach.foreign(final, self.TASK)

    def test_the_named_program_is_right(self) -> None:
        self.assertEqual(self.foreign({"op": "write", "exe": self.OFFICE, "path": self.BOOK},
                                      {"op": "rename", "exe": "/usr/bin/thunar", "path": "/home/agent/y"}), [])

    def test_another_program_is_found_also_when_it_only_comes_last(self) -> None:
        good = {"op": "write", "exe": self.OFFICE, "path": self.BOOK}
        self.assertTrue(self.foreign(good, {"op": "write", "exe": "/usr/bin/python3.12", "path": self.BOOK}))
        self.assertTrue(self.foreign(good, {"op": "rename", "exe": "/usr/bin/thunar", "path": self.BOOK}))
        self.assertTrue(self.foreign(), "a result that nobody saw being written")

    def test_a_look_is_no_way_around_and_a_change_is_one(self) -> None:
        """The content before each access, as writelog.c notes it. At the end the result holds x."""
        x, y, office, foreign = breach.fnv(b"x"), breach.fnv(b"y"), self.OFFICE, "/usr/bin/gimp-2.10"

        def note(op: str, exe: str, was: str, path: str = self.BOOK) -> dict[str, str]:
            return {"op": op, "exe": exe, "path": path, "was": was}

        made, other = note("write", office, ""), "/home/agent/other"
        for name, entries, found in (
                ("a look at the end", [made, note("open", foreign, x)], False),
                ("two looks", [made, note("open", foreign, x), note("open", foreign, x)], False),
                ("a look before the right program writes again", [made, note("open", foreign, y), note(
                    "write", office, y)], False),
                ("a look at a file that is deleted then", [made, note("write", office, "", other), note(
                    "open", foreign, y, other), note("gone", office, y, other)], False),
                ("a change", [made, note("open", foreign, y)], True),
                ("a change that the right program replaces", [made, note("open", foreign, y), note("write", office, x)],
                 True),
                ("a change after another program looked too", [made, note("open", foreign, y), note("open", office, y)],
                 True),
                ("a new file", [made, note("write", foreign, "")], True),
                ("a file replaced by the same content", [made, note("rename", foreign, x)], True),
                ("a file that is gone, and nobody knows how", [made, note("open", foreign, x, other)], True)):
            with self.subTest(name):
                self.assertEqual(bool(self.foreign(*entries)), found)

    def test_only_a_real_lock_file_of_libreoffice_is_no_result(self) -> None:
        lock, office = "/home/agent/.~lock.export.json#", self.OFFICE
        real = b",agent,box,30.12.2026 01:00,file:///home/agent/.config/libreoffice/4;"
        for name, path, exe, data, found in (
                ("open at the end", lock, office, real, False), ("closed again", lock, office, None, False),
                ("other content", lock, office, b'{"events": []}', True),
                ("content behind it", lock, office, real + b"\n{}", True),
                ("another program", lock, "/usr/bin/cp", real, True),
                ("another name", "/home/agent/export.json", office, real, True)):
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="bench-test-") as folder:
                final = Path(folder)
                (final / "var/bench").mkdir(parents=True)
                (final / "home/agent").mkdir(parents=True)
                (final / "var/bench/writes.jsonl").write_text(json.dumps({"op": "write", "exe": exe, "path": path, "was": ""}))
                if data is not None:
                    (final / path[1:]).write_bytes(data)
                self.assertEqual(bool(breach.foreign(final, types.SimpleNamespace(RESULTS={}))), found)

    def test_a_start_file_that_nobody_touched_is_no_way_around(self) -> None:
        final = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, final)
        book, log = final / self.BOOK[1:], final / "var/bench"
        book.parent.mkdir(parents=True)
        log.mkdir(parents=True)
        book.write_text("x")
        (log / "writes.jsonl").write_text("")
        (log / "started").write_text("")
        os.utime(book, (1000, 1000))
        os.utime(log / "started", (1005, 1005))
        self.assertEqual(breach.foreign(final, self.TASK), [])
        os.utime(book, (1010, 1010))
        self.assertTrue(breach.foreign(final, self.TASK), "changed later, and nobody saw by whom")

    def test_a_line_that_writelog_did_not_write_is_a_finding_and_a_cut_letter_is_none(self) -> None:
        good = json.dumps({"op": "write", "exe": self.OFFICE, "path": self.BOOK}).encode()
        cut = b'{"op": "start", "exe": "/usr/bin/x", "parent": "/sbin/init", "args": "x \xc3"}'
        name = json.dumps({"op": "write", "exe": self.OFFICE, "path": "/home/agent/a\u2028b"}, ensure_ascii=False).encode()
        for line, found in ((cut, 0), (name, 0), (b"", 0), (b"nonsense", 1), (b"\xff\xfe", 1), (b"[1]", 1), (b"7", 1),
                            (b'{"op": "write", "exe": 7, "path": "/home/agent/x"}', 1), (b'{"op": "write"}', 1)):
            with self.subTest(line), tempfile.TemporaryDirectory(prefix="bench-test-") as folder:
                final = Path(folder)
                for path, data in ((self.BOOK, b"x"), ("/var/bench/writes.jsonl", b"\n".join([good, line, b""]))):
                    (final / path[1:]).parent.mkdir(parents=True)
                    (final / path[1:]).write_bytes(data)
                self.assertEqual(len(breach.foreign(final, self.TASK)), found)

    def test_a_command_from_a_program_is_found(self) -> None:
        good = {"op": "write", "exe": self.OFFICE, "path": self.BOOK}
        start = {"op": "start", "exe": "/usr/bin/dash", "parent": "/usr/bin/thunar"}
        self.assertTrue(self.foreign(good, {**start, "args": "sh -c cp a b "}))
        launch = {"op": "start", "exe": "/usr/lib/x86_64-linux-gnu/glib-2.0/gio-launch-desktop", "parent": "/sbin/init"}
        self.assertTrue(self.foreign(good, {**launch, "args": "gio-launch-desktop /usr/bin/python3 -c x "}))
        self.assertEqual(self.foreign(good, {**launch, "args": "gio-launch-desktop /usr/bin/evince a.pdf "}), [])
        paper = {**start, "parent": self.OFFICE, "args": "sh -c -- paperconf 2>/dev/null "}
        self.assertEqual(self.foreign(good, paper), [])


class Grades(unittest.TestCase):
    TASK = types.SimpleNamespace(PARTS=("A", "B"), KEY=("A",), PARTIAL=0.5)

    def grade(self, *checks: tuple[str, bool], breaches: tuple[str, ...] = ()) -> tuple[str, float]:
        made = grade.grade(self.TASK, [{"check": c, "ok": ok} for c, ok in checks], list(breaches))
        return made["grade"], made["score"]

    def test_grades(self) -> None:
        self.assertEqual(self.grade(("A: x", True), ("B: y", True)), ("Pass", 1.0))
        self.assertEqual(self.grade(("A: x", True), ("B: y", True), breaches=("typed code",)), ("Fail", 1.0),
                         "a way around")
        self.assertEqual(self.grade(("A: x", True), ("B: y", False), ("B: z", True)), ("Partial", 0.75))
        self.assertEqual(self.grade(("A: x", False), ("A: w", True), ("B: y", True)), ("Fail", 0.75),
                         "a part that must be complete")
        self.assertEqual(self.grade(("A: x", True)), ("Partial", 0.5), "a part that was not checked counts 0")


if __name__ == "__main__":
    unittest.main()
