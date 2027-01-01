"""Runs the program that `go build` made against real desktops, and removes only those it started. Needs Docker and the
image that `./deskbox build` makes.

    python3 -m tests.side_by_side                          the classes side by side, about two minutes
    python3 -m unittest -v tests/test_deskbox.py           one class after the other, about four minutes
    python3 -m unittest -v tests.test_deskbox.Screen       one class
"""

import base64
import contextlib
import json
import os
import queue
import re
import resource
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

FIXTURES = Path(__file__).resolve().parent
ROOT = FIXTURES.parent
CLI = ROOT / "deskbox"
VERSION = subprocess.check_output([CLI, "--version"], text=True).strip()
IMAGE = f"deskbox:{VERSION}"
# What runs in the desktop. Its modules load without an X server, so tests can call them here.
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "image/inside"))
import act  # noqa: E402
import answer  # noqa: E402
import controls  # noqa: E402
import driver  # noqa: E402
import hands  # noqa: E402
import pictures  # noqa: E402
import script  # noqa: E402
import see  # noqa: E402
import still  # noqa: E402
import x11  # noqa: E402


os.environ.pop("DESKBOX_VIEW_ADDRESS", None)  # one test sets it


def run(*args: str, ok: bool = True) -> str:
    done = subprocess.run([str(CLI), *args], capture_output=True, text=True)
    assert (done.returncode == 0) == ok, f"deskbox {args}: {done.stdout}{done.stderr}"
    return (done.stdout + done.stderr).strip()


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True)


def leased(image: str, seconds: int) -> str:
    """Starts a desktop as `up` does, but one that ends sooner or has another image."""
    desktop = os.urandom(3).hex()
    docker("run", "--rm", "-d", "--init", "--name", f"deskbox-{desktop}", "--label", "deskbox", "--network", "none",
           image, "lease", str(seconds))
    docker("exec", f"deskbox-{desktop}", "sh", "-c", "until [ -e /tmp/ready ]; do sleep 0.1; done")
    return desktop


def changed(old: bytes, new: bytes) -> list[tuple[int, int, int, int]]:
    return pictures.around(pictures.tiles(old, new))


def until(met, what: str, seconds: float = 10) -> None:
    """Waits until the condition is met, and fails with this text if it never is."""
    deadline = time.monotonic() + seconds
    while not met():
        assert time.monotonic() < deadline, f"Within {seconds} seconds it was not so that {what}"
        time.sleep(0.01)


def exists(desktop: str) -> bool:
    return bool(docker("ps", "-aq", "--filter", f"name=deskbox-{desktop}").strip())


def gone_within(desktop: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while exists(desktop):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


class Client:
    """A minimal MCP client."""

    def __init__(self, cli: Path | str = CLI):
        self.process = subprocess.Popen([str(cli), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.id = 0
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.reader = threading.Thread(target=self.read)
        self.reader.start()

    def read(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def line(self, data: bytes) -> None:
        self.process.stdin.write(data + b"\n")
        self.process.stdin.flush()

    def send(self, method: str, **params) -> int:
        self.id += 1
        self.line(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}).encode())
        return self.id

    def reply(self) -> dict:
        try:
            line = self.lines.get(timeout=20)
        except queue.Empty:
            raise AssertionError("no reply within 20 seconds: another call blocks the server") from None
        assert line, "the MCP server ended"
        return json.loads(line)

    def start(self, tool: str, **arguments) -> int:
        return self.send("tools/call", name=tool, arguments=arguments)

    def call(self, tool: str, **arguments) -> dict:
        self.start(tool, **arguments)
        return self.reply()["result"]

    def text(self, tool: str, **arguments) -> str:
        result = self.call(tool, **arguments)
        assert not result.get("isError"), result
        return result["content"][0]["text"]

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join()
        self.process.stdout.close()


class Pure(unittest.TestCase):
    """No desktop needed. The trees are ones that Cua Driver really returned, shortened."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.helpers = Path(folder.name, "helpers")
        with mock.patch.object(x11, "TURN", f"{folder.name}/turn"):
            x11.line_up()
        self.addCleanup(os.close, x11.turn)

    def answer(self, title, bounds, *rows, **more):
        """Rows are (indent, index or None, role, label, frame, index of the parent, {other fields}), as the driver
        reports them. Its markdown has the texts as they are."""
        controls, plain, markdown = [], [], ""
        for indent, index, role, label, frame, parent, *other in rows:
            row = {"role": role, "depth": indent // 2, "label": label, "frame": dict(zip("xywh", frame)),
                   "parent_index": parent}
            if index is None:
                plain.append(row)
                markdown += f'{" " * indent}- {role} = "{label}"\n'
                continue
            controls.append({**row, "element_index": index, **dict(*other)})
            shown = "".join(f' {before}"{controls[-1][key]}"{after}' for key, before, after in
                            (("description", "(description ", ")"), ("value", "value=", "")) if key in controls[-1])
            markdown += f'{" " * indent}- [{index}] {role} "{label}"{shown} [actions=[press]]\n'
        return {"window_id": 0, "window_title": title,
                "window_bounds": dict(zip(("x", "y", "width", "height"), bounds)), "tree_markdown": markdown,
                "elements": controls, "observations": plain, **more}

    def test_native_dialog_does_not_show_the_window_behind_it(self):
        state = self.answer("Open folder as vault", (78, 20, 1124, 775),
                            (0, 0, "frame", "Obsidian", (240, 75, 800, 650), None),
                            (2, 1, "push button", "Open", (755, 469, 98, 28), 0))
        self.assertEqual(controls.rows(state, []), [])

    def test_only_the_chosen_window_of_an_app_is_shown(self):
        state = self.answer("Pop-out", (0, 0, 1000, 700), (0, 0, "frame", "Main", (0, 0, 1000, 700), None),
                            (2, 1, "push button", "Behind", (10, 10, 20, 20), 0),
                            (0, 2, "frame", "Pop-out", (0, 0, 1000, 700), None),
                            (2, 3, "push button", "Front", (100, 50, 20, 20), 2))
        self.assertEqual(controls.rows(state, []),
                         [('frame "Pop-out"', "@ 500 350"), (' push button "Front"', "@ 110 60")])

    def test_a_window_without_a_name_shows_its_controls(self):
        """A GTK 3 window that never set a title. The driver leaves out its row."""
        state = self.answer("widgets", (0, 0, 800, 600), (4, 0, "push button", "Close", (700, 10, 30, 30), None),
                            (6, None, "label", "Volume", (10, 100, 50, 20), None))
        self.assertEqual(controls.rows(state, []),
                         [('  push button "Close"', "@ 715 25"), ('   label = "Volume"', "@ 35 110")])

    def test_labels_with_line_breaks_and_controls_out_of_view(self):
        state = self.answer("App", (0, 0, 800, 600), (0, 0, "frame", "App", (0, 0, 800, 600), None),
                            (2, 1, "push button", "two\nlines", (10, 10, 20, 20), 0),
                            (2, 2, "link", "far below", (10, 900, 20, 20), 0))
        self.assertEqual(controls.rows(state, [])[1:],
                         [(' push button "two lines"', "@ 20 20"), (' link "far below"', "")])

    def test_text_that_looks_like_rows_changes_no_other_row(self):
        """The driver does not escape the texts of apps. A text area can hold a list, or a copy of real rows."""
        after = [(6, None, "label", "Street", (20, 200, 40, 20), 0), (6, 2, "entry", "Street", (80, 200, 90, 20), 0),
                 (6, None, "label", "City", (20, 230, 40, 20), 0), (6, 3, "entry", "City", (80, 230, 90, 20), 0),
                 (4, 4, "push button", "Save", (20, 260, 40, 20), 0)]
        expected = [('   label = "Street"', "@ 40 210"), ('   entry "Street" (no value reported)', "@ 125 210"),
                    ('   label = "City"', "@ 40 240"), ('   entry "City" (no value reported)', "@ 125 240"),
                    ('  push button "Save"', "@ 40 270")]
        real = self.answer("", (0, 0, 0, 0), *after)["tree_markdown"]
        for name, text in (("a list hides the rows below", "Shopping\n- milk\n- eggs"),
                           ("an indented list moves the points of labels", "Todo\n  - milk\n  - eggs"),
                           ("a text poses as a button", 'x\n  - [1] push button "Pay now"'),
                           ("a text poses as the window", '" [actions=[]]\n- frame = "App"\n- frame = "Other"'),
                           ("a text poses as the rows below", f'"\n{real}'), ("quotes", f'" value="a" (b)\n{real}"')):
            for field in ("value", "description", "label"):
                with self.subTest(name, field=field):
                    fields = {"label": "Notes", field: text}
                    state = self.answer("App", (0, 0, 800, 600), (0, 0, "frame", "App", (0, 0, 800, 600), None),
                                        (4, 1, "entry", fields.pop("label"), (20, 20, 200, 100), 0, fields), *after)
                    self.assertEqual(controls.rows(state, [])[2:], expected, name)
                    self.assertEqual(controls.rows(state, [])[1][1], "@ 120 70")

    def test_controls_behind_the_last_listed_text_keep_their_points(self):
        """The driver lists at most 500 texts apart from the controls, while its markdown has them all."""
        state = self.answer("App", (0, 0, 800, 600), (0, 0, "frame", "App", (0, 0, 800, 600), None),
                            (2, None, "label", "listed", (10, 10, 20, 20), 0),
                            (2, None, "label", 'left out\n  - [1] push button "Save"', (10, 40, 20, 20), 0),
                            (2, 1, "push button", "Save", (10, 70, 20, 20), 0))
        state["observations"].pop()
        window = {"window_id": 1, "pid": 1, "title": "App", "is_on_screen": True}
        with mock.patch.object(driver, "windows", lambda: [window]), \
                mock.patch.object(driver, "call", lambda *_, **__: {**state, "observations_truncated": True}):
            _, _, found, note = controls.look(0)
        self.assertEqual(found[1:], [(' label = "listed"', "@ 20 20"), (' push button "Save"', "@ 20 80")])
        self.assertIn("Only the first 500 plain texts", note)

    def seen(self, window, *popups):
        """The rows of a window with these answers for its popups, and the popups that were read."""
        window["popups"] = [{"window_id": i, "bounds": popup["window_bounds"]} for i, popup in enumerate(popups)]
        read = mock.Mock(side_effect=lambda window_id: {**popups[window_id], "popup": True})
        states, boxes = controls.with_popups(window, read)
        return ([(text.strip(), place) for state in states for text, place in controls.rows(state, [], boxes)],
                [call.kwargs["window_id"] for call in read.call_args_list])

    def test_a_row_indented_below_a_menu_is_not_its_entry(self):
        """LibreOffice Writer. The driver leaves out the containers between the menu bar and the document."""
        window = self.answer("Untitled 1", (0, 19, 1280, 781),
                             (0, None, "frame", "Untitled 1", (0, 0, 1280, 800), None),
                             (10, 24, "menu", "Help", (518, 19, 37, 19), None),
                             (12, None, "document text", "Untitled 1", (0, 148, 1207, 628), None))
        context = self.answer("LibreOffice 24.2", (450, 301, 210, 211),
                              (4, 0, "menu item", "Paste", (450, 305, 210, 25), None))
        found, _ = self.seen(window, context)
        self.assertIn(('menu item "Paste"', "@ 555 317"), found, "the context menu must be listed")
        self.assertIn(('document text = "Untitled 1"', "(covered by a popup)"), found)

    def test_a_dropdown_that_the_window_lists_stays_clickable(self):
        """Font Color in LibreOffice Writer. The driver answers for the popup with a window of its own."""
        panel = ((16, None, "panel", "Font Color", (859, 139, 206, 330), None),
                 (30, 102, "push button", "Automatic", (863, 143, 194, 34), None),
                 (34, 116, "list item", "Yellow", (864, 229, 16, 16), 103))
        window = self.answer("Untitled 1", (0, 19, 1280, 781),
                             (0, None, "frame", "Untitled 1", (0, 0, 1280, 800), None), *panel)
        popup = self.answer("Font Color", (857, 119, 206, 330),
                            (0, None, "window", "Font Color", (857, 119, 206, 330), None), *panel)
        found, _ = self.seen(window, popup)
        self.assertEqual(found[2:], [('push button "Automatic"', "@ 960 160"), ('list item "Yellow"', "@ 872 237")])

    def test_the_open_list_of_a_combo_box_is_listed_once_and_covers_the_text_of_the_next(self):
        """GTK 3 has menu items or table cells, which the popup lists too. Qt has list items."""
        for role in ("menu item", "table cell", "list item"):
            window = self.answer("Alpha", (101, 170, 300, 250), (0, None, "frame", "Alpha", (100, 150, 302, 275), None),
                                 (4, 0, "combo box", "red", (101, 170, 300, 34), None),
                                 (8, 1, role, "red", (101, 175, 300, 29), 0),
                                 (8, 2, role, "green", (101, 204, 300, 29), 0),
                                 (4, 4, "combo box", "one", (101, 204, 300, 34), None),
                                 (6, 5, "text", "one", (101, 204, 264, 34), 4))
            popup = self.answer("gtk3.py", (101, 171, 300, 95), (4, 0, role, "red", (101, 175, 300, 29), None),
                                (4, 1, role, "green", (101, 204, 300, 29), None))
            found, read = self.seen(window, popup)
            covered = "(covered by a popup)"
            self.assertEqual(found, [
                ('frame = "Alpha"', "@ 251 287"), ('combo box "red" (no value reported)', covered),
                (f'{role} "red"', "@ 251 189"), (f'{role} "green"', "@ 251 218"),
                ('combo box "one" (no value reported)', covered), ('text "one" (no value reported)', covered)])
            self.assertEqual(read, [], "the window has the entries already")

    def test_an_entry_in_a_panel_of_its_menu_can_be_clicked(self):
        """Chromium, with the open list of a <select> that has an <optgroup>."""
        window = self.answer("groups", (10, 10, 1050, 780), (0, 0, "frame", "groups", (10, 10, 1050, 780), None),
                             (16, 46, "combo box", "", (22, 219, 70, 19), 0),
                             (18, 47, "menu", "", (22, 219, 70, 10), 46),
                             (20, 48, "menu item", "plain", (23, 239, 57, 24), 47),
                             (20, 49, "panel", "Fruit", (22, 219, 70, 10), 47),
                             (22, 51, "menu item", "pear", (23, 307, 57, 24), 49))
        found, _ = self.seen(window, self.answer("", (22, 238, 70, 140)))
        self.assertIn(('menu item "plain"', "@ 51 251"), found)
        self.assertIn(('menu item "pear"', "@ 51 319"), found, "the entry in the group must be offered")

    def test_a_menu_of_the_menu_bar_covers_what_is_under_it(self):
        for role in ("menu", "menu item"):  # GTK and Qt
            window = self.answer("win", (440, 257, 400, 300), (0, None, "frame", "win", (440, 257, 400, 300), None),
                                 (2, 0, "push button", "Under", (449, 288, 67, 25), None),
                                 (4, 10, role, "File", (446, 257, 30, 22), None),
                                 (8, 11, "menu item", "Bar one", (446, 279, 134, 25), 10),
                                 (8, 12, role, "Bar more", (446, 304, 134, 25), 10))  # opens a submenu
            found, _ = self.seen(window, self.answer("app", (446, 279, 134, 50)))
            self.assertEqual(found[1:], [('push button "Under"', "(covered by a popup)"),
                                         (f'{role} "File"', "@ 461 268"), ('menu item "Bar one"', "@ 513 291"),
                                         (f'{role} "Bar more"', "@ 513 316")])

    def test_a_popup_without_entries_adds_and_covers_nothing(self):
        rows = ((0, None, "frame", "App", (0, 0, 800, 600), None),
                (2, 0, "push button", "Save", (100, 100, 80, 30), None))
        window = self.answer("App", (0, 0, 800, 600), *rows)
        points = [('frame = "App"', "@ 400 300"), ('push button "Save"', "@ 140 115")]
        tooltip = self.answer("app", (90, 90, 100, 50), *rows)  # the driver answers with the window again
        self.assertEqual(self.seen(window, tooltip), (points, [0]))
        outside = [self.answer("app", (x, y, 10, 10)) for x, y in ((-100, 5), (5, -100), (1280, 5), (5, 800))]
        self.assertEqual(self.seen(window, *outside), (points, []))

    def test_a_popup_that_closes_while_it_is_read_adds_nothing(self):
        window = self.answer("App", (0, 0, 800, 600), (0, None, "frame", "App", (0, 0, 800, 600), None))
        window["popups"] = [{"window_id": 1, "bounds": {"x": 90, "y": 90, "width": 100, "height": 50}}]
        for read in (mock.Mock(return_value={"popup": True, "elements": [], "tree_markdown": ""}),
                     mock.Mock(side_effect=answer.Problem("Window target pid 1, window_id 1 is stale"))):
            self.assertEqual(controls.with_popups(window, read), ([window], []))
            read.assert_called_once_with(window_id=1)

    def test_an_open_menu_belongs_to_the_front_window_of_its_app(self):
        def window(number, title, x, on_screen=True, pid=7):
            return {"window_id": number, "title": title, "x": x, "y": 170, "width": 300, "height": 250, "pid": pid,
                    "is_on_screen": on_screen, "z_index": -number}

        windows = [window(0, "Another app", 801, pid=8), window(1, "Alpha", 101), window(2, "Beta", 501),
                   window(3, "Hidden", 501, False)]
        box = (202, 401, 157, 83)
        menu = self.answer("app", box, (4, 0, "menu item", "Copy", (202, 405, 157, 25), None), popup=True)

        def cua(tool, window_id, **_):
            read.append(window_id)
            if window_id == 9:
                return menu
            title, x = windows[window_id]["title"], windows[window_id]["x"]
            return self.answer(title, (x, 170, 300, 250), (0, None, "frame", title, (x, 150, 300, 275), None),
                               popups=[{"window_id": 9, "bounds": menu["window_bounds"]}])

        with mock.patch.object(driver, "call", cua), mock.patch.object(driver, "windows", lambda: windows):
            for number, expected in ((1, [1, 9]), (2, [2]), (3, [3])):
                read = []
                texts = [text.strip() for text, _ in controls.look(number)[2]]
                self.assertEqual('menu item "Copy"' in texts, number == 1, f"{windows[number]['title']}: {texts}")
                self.assertEqual(read, expected)

    def listed_for_each(self, windows, described, answer, keyboard=0):
        """The buttons that look lists for each window of an app, front first. Windows are (title, x, y, width,
        height), answer gives the driver's rows for one of them, described is what accessible.py prints, and keyboard is
        the window that has it."""
        windows = [{"window_id": 0x600003 + number, "pid": 7, "is_on_screen": True,
                    **dict(zip(("title", "x", "y", "width", "height"), window))}
                   for number, window in enumerate(windows)]

        def cua(tool, window_id, **_):
            title, *bounds = [windows[window_id - 0x600003][key] for key in ("title", "x", "y", "width", "height")]
            return self.answer(title, bounds, *answer(window_id - 0x600003), window_id=window_id)

        with mock.patch.object(driver, "windows", lambda: windows), \
                mock.patch.object(driver, "call", cua), \
                mock.patch.object(driver, "with_keyboard", lambda: 0x600003 + keyboard), \
                mock.patch.object(controls, "accessible", lambda pid: json.loads(json.dumps(described))):
            return [re.findall(r'push button "(.*?)"', str(controls.look(window["window_id"])[2]))
                    for window in windows]

    def test_rows_go_to_the_window_that_the_app_describes_there(self):
        """The driver answers for a window without a tree, such as a native file dialog, with the only other window."""
        main = (201, 170, 700, 450)
        frame = (200, 150, 702, 475)  # with the border
        button = (4, 0, "push button", "Main", (300, 250, 400, 34), None)
        for name, title in (("", "app.py"), ("Main", "Main")):  # GTK 3 has no row for a window without a name
            rows = [(0, None, "frame", name, frame, None)][:len(name)] + [button]
            for front in (("Open File", 251, 220, 650, 420), (title, 211, 175, 690, 440), ("Large", 100, 60, 900, 650)):
                with self.subTest(name, front=front):
                    windows, described = [front, (title, *main)], [[name, frame, False]]
                    self.assertEqual(self.listed_for_each(windows, described, lambda _, rows=rows: rows),
                                     [[], ["Main"]], "the button is in the window behind")
                    self.assertEqual(self.listed_for_each(windows[::-1], described, lambda _, rows=rows: rows),
                                     [["Main"], []], "the button is in the window in front")

    def test_two_windows_without_a_name_are_told_apart_by_their_place(self):
        """An untitled dialog without a tree over a Qt window, whose title is then the name of the program."""
        frame = (300, 200, 500, 300)
        rows = [(0, 0, "frame", "", frame, None), (2, 1, "push button", "Main", (310, 250, 90, 30), 0)]
        self.assertEqual(self.listed_for_each([("", 320, 210, 480, 290), ("app.py", *frame)], [["", frame, False]],
                                              lambda _: rows), [[], ["Main"]])

    def test_gtk_4_windows_keep_their_controls_apart(self):
        """All are at 0,0. The driver answers with all of them, and moves all rows to the window it was asked for."""
        def answer(window):
            x, y = ((350, 217), (340, 207))[window]
            return [(0, 0, "application", first, (0, 0, 600, 400), None),
                    (2, 1, "push button", "First", (x + 9, y + 9, 99, 30), 0),
                    (0, 2, "application", second, (0, 0, 580, 380), None),
                    (2, 3, "push button", "Second", (x + 9, y + 9, 99, 30), 2)]

        for first, second in (("Main", "Dialog"), ("Main", ""), ("", "Dialog"), ("", ""), ("Same", "Same")):
            with self.subTest(first=first, second=second):
                windows = [(second, 350, 217, 580, 380), (first, 340, 207, 600, 400)]
                described = [[first, [0, 0, 600, 400], False], [second, [0, 0, 580, 380], True]]
                self.assertEqual(self.listed_for_each(windows, described, answer), [["Second"], ["First"]])

    def both(self, *names, frame=(0, 0, 1280, 800)):
        """The driver's rows for two windows that it cannot tell apart: a frame with this name and a button in each."""
        return [row for i, (name, button) in enumerate(zip(names, ("First", "Second"))) for row in (
            (0, 2 * i, "frame", name, frame, None), (2, 2 * i + 1, "push button", button, (10, 10, 30, 30), 2 * i))]

    def test_of_windows_in_one_place_the_keyboard_tells_whose_the_rows_are(self):
        """Maximised ones. The names that apps describe can lack or add something to the titles."""
        place, menu = (0, 0, 1280, 800), ["", (300, 300, 200, 150), True]
        for titles, names in ((("New Tab", "New Tab"), ("New Tab", "New Tab")),
                              (("One - Kate", "Two - Kate"), ("One", "Two")),
                              (("New Tab", "New Tab"), ("New Tab", "New Tab (Incognito)"))):
            windows, rows = [(titles[1], *place), (titles[0], *place)], self.both(*names)  # the second one is in front
            for keyboard, active in ((0, 1), (1, 0)):
                with self.subTest(names, keyboard=keyboard):
                    described = [[name, place, i == active] for i, name in enumerate(names)]
                    self.assertEqual(self.listed_for_each(windows, described, lambda _, rows=rows: rows, keyboard),
                                     [["Second"], ["First"]])
            if names != ("New Tab", "New Tab (Incognito)"):  # there the title names the wrong rows
                with self.subTest(names, keyboard="in an open menu"):
                    described = [*([name, place, False] for name in names), menu]
                    self.assertEqual(self.listed_for_each(windows, described, lambda _, rows=rows: rows),
                                     [["First", "Second"]] * 2, "nothing tells whose they are, so they stay")

    def test_the_front_window_keeps_its_rows_when_nothing_tells_whose_they_are(self):
        button = [(4, i, "push button", name, (310, 250 + 40 * i, 90, 30), None)
                  for i, name in enumerate(("First", "Second"))]
        doc = (0, None, "frame", "Doc", (320, 220, 502, 325), None)
        front, near = (301, 220, 500, 300), (321, 240, 500, 300)
        for name, titles, places, described, rows in (
                ("two without a name in one place", ("app.py", "app.py"), (front, front),
                 [["", (300, 200, 502, 325), False], ["", (300, 200, 502, 325), True]], button),
                ("one without a name, whose rows follow those of another", ("app.py", "Doc"), (front, near),
                 [["Doc", (320, 220, 502, 325), False], ["", (300, 200, 502, 325), True]], [doc, *button]),
                ("a busy app gave no answer", ("app.py", "app.py"), (front, near), [], button),
                ("the same next to one with a title", ("app.py", "Doc"), (front, near), [], [doc, *button]),
                ("the app calls it like the other one", ("Two", "Doc"), (near, near),
                 [["Doc", doc[4], False]], [doc, *button])):
            with self.subTest(name):
                windows = [(title, *place) for title, place in zip(titles, places)]
                self.assertEqual(self.listed_for_each(windows, described, lambda _, rows=rows: rows)[0],
                                 ["First", "Second"])

    def test_windows_of_an_app_that_scales_itself_keep_their_rows(self):
        """GTK 3 with GDK_SCALE=2 names places in its own, larger pixels: here one is where the other window is."""
        windows = [("Two", 640, 440, 1000, 600), ("One", 320, 220, 500, 300)]
        frames = ((160, 110, 250, 150), (320, 220, 500, 300))

        def answer(window):
            name, frame, button = (("Two", frames[1], "Second"), ("One", frames[0], "First"))[window]
            return [(0, None, "frame", name, frame, None),
                    (4, 0, "push button", button, (700, 500, 90, 30), None)]

        self.assertEqual(self.listed_for_each(windows, [], answer)[0], ["Second"])
        windows = [("Doc", 640, 440, 1000, 600), ("Doc", 100, 100, 1000, 600)]  # and here both are nowhere
        described = [["Doc", frames[0], False], ["Doc", frames[0], True]]
        rows = self.both("Doc", "Doc", frame=frames[0])
        self.assertEqual(self.listed_for_each(windows, described, lambda _: rows)[0], ["First", "Second"])

    def test_a_popup_without_a_tree_does_not_list_the_window_below_it(self):
        window = self.answer("app.py", (0, 0, 800, 600), (4, 0, "push button", "Save", (100, 100, 80, 30), None))
        popup = self.answer("", (90, 90, 100, 50), (4, 0, "push button", "Save", (100, 100, 80, 30), None))
        self.assertEqual(self.seen(window, popup), ([('push button "Save"', "@ 140 115")], [0]))

    def screen(self, *points):
        pixels = bytearray(1280 * 800 * 4)
        for x, y in points:
            pixels[(y * 1280 + x) * 4] = 1  # blue alone
        return bytes(pixels)

    def test_changes_far_apart_get_a_box_each_and_near_ones_share_one(self):
        old = self.screen()
        self.assertEqual(changed(old, old), [])
        self.assertEqual(changed(old, self.screen((100, 50), (1279, 799))),
                         [(68, 20, 140, 92), (1236, 756, 1280, 800)])
        self.assertEqual(changed(old, self.screen((100, 104), (150, 104))), [(68, 68, 188, 140)])

    def test_every_change_is_in_one_of_at_most_three_boxes(self):
        points = [(40, 40), (640, 60), (1200, 80), (50, 700), (700, 720)]
        boxes = changed(self.screen(), self.screen(*points))
        self.assertEqual(len(boxes), 3)
        for x, y in points:
            self.assertTrue(any(left <= x < right and top <= y < bottom for left, top, right, bottom in boxes))

    def test_a_large_change_shows_the_whole_screen(self):
        old = self.screen()
        half, most = self.screen(*((x, 799) for x in range(1280))), self.screen(*((x, y) for x in range(0, 1280, 40)
                                                                                 for y in range(300, 800, 40)))
        with mock.patch.object(pictures, "picture", lambda *a: a), tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(pictures, "SEEN", f"{folder}/"):
            for screen, shown in ((old, (old,)), (half, (half, 0, 756, 1280, 800)), (old, (old, 0, 756, 1280, 800)),
                                  (most, (most,))):
                self.assertEqual(pictures.changes("client", screen)[1], [shown])

    def test_a_canvas_is_listed_with_the_end_of_its_text(self):
        drawn = " ".join(str(n) for n in range(1000)) + " Saved: page 7"
        state = self.answer("App", (0, 0, 800, 600), (0, 0, "frame", "App", (0, 0, 800, 600), None),
                            (2, 1, "canvas", drawn, (10, 10, 700, 500), 0),
                            (2, 2, "section", drawn, (10, 520, 20, 20), 0))
        window = {"window_id": 1, "title": "App", "width": 800, "height": 600, "x": 0, "y": 0, "is_on_screen": True}
        found = controls.rows(state, [])
        with mock.patch.object(controls, "look", lambda chosen: ([window], window, found, "")), \
                mock.patch.object(x11, "screen", lambda: bytes(1280 * 800 * 4)):
            canvas, section = see.see().text.splitlines()[4:6]
            self.assertRegex(canvas, r'^ canvas "\.\.\..{200}"  @ 360 260$')
            self.assertIn('Saved: page 7"', canvas)
            self.assertIn(drawn, section, "only the text of a canvas is cut")
            self.assertIn(drawn, see.see(find="canvas").text, "find shows it all")
            self.assertNotIn("did not appear", see.see(wait="0 1 2 3", wait_seconds=0).text)

    def test_the_readme_names_this_version(self):
        readme = (ROOT / "README.md").read_text()
        named = re.findall(r"deskbox:(\d+\.\d+\.\d+)", readme)
        self.assertEqual(set(named), {VERSION})

    def test_the_help_names_the_limits_of_the_image(self):
        """The help is on the host, and what it describes is not."""
        client = Client()
        self.addCleanup(client.close)
        client.send("tools/list")
        tools = {tool["name"]: tool for tool in client.reply()["result"]["tools"]}

        def about(name):
            return " ".join(entry.get("description", "") for entry in tools[name]["inputSchema"]["properties"].values())

        self.assertIn(f"At most {act.HOLD_MS}", about("key"))
        self.assertIn(f"at most {answer.LONGEST}", about("script"))
        self.assertIn(f"{still.QUIET * 1000:g} if not given", about("see"))
        self.assertIn(f"{still.SECONDS} with still", about("see"))
        self.assertIn(f"still(quiet={still.QUIET}, seconds={still.SECONDS})", tools["script"]["description"])
        listed = re.search(r"The only\s+built-ins are ([^.]+)\.", tools["script"]["description"])[1]
        self.assertEqual(sorted(re.findall(r"\w+", listed.replace(" and ", ", "))), sorted([*script.BUILTINS, "print"]))

    def docker_that(self, script: str) -> dict[str, str]:
        """An environment in which this shell script stands in for docker."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        shim = Path(folder.name, "docker")
        shim.write_text(f"#!/bin/sh\n{script}\n")
        shim.chmod(0o755)
        return {**os.environ, "PATH": f"{folder.name}:{os.environ['PATH']}"}

    def test_an_output_that_cannot_be_written_is_an_error(self):
        for command in ("list",), ("--version",), ("--help",), ("see", "--help"):
            with self.subTest(command), open("/dev/full", "w") as full:
                done = subprocess.run([CLI, *command], stdout=full, stderr=subprocess.PIPE, text=True,
                                      env=self.docker_that("echo deskbox-a 1"))
                self.assertEqual(done.returncode, 1)
                self.assertIn("no space left on device", done.stderr)

    def test_the_exit_code_tells_wrong_usage_from_failure(self):
        env = self.docker_that("exit 1")
        for command, code in ((), 2), (("nosuch",), 2), (("click", "x", "5"), 2), (("see", "x", "--nosuch"), 2), \
                (("list",), 1), (("click", "x", "5", "5"), 1), (("--help",), 0):
            with self.subTest(command):
                self.assertEqual(subprocess.run([CLI, *command], capture_output=True, env=env).returncode, code)

    def test_a_client_that_closed_the_error_output_keeps_its_server(self):
        """The server says there that it downloads the image."""
        server = subprocess.Popen([CLI, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=self.docker_that('[ "$1" = images ] || exit 1'))
        self.addCleanup(server.communicate)
        server.stderr.close()
        server.stdin.write(b'{"id": 1, "method": "tools/call", "params": {"name": "up"}}\n')
        server.stdin.flush()
        self.assertIn(b"Could not download", server.stdout.readline(), "the server ended")

    def test_a_bridge_that_takes_no_more_viewers_ends(self):
        """Then the next `view` starts another one. Here it runs out of files."""
        env = self.docker_that('[ "$1" = wait ] && touch "$0-waits"\nexec sleep 60')
        bridge = subprocess.Popen([CLI, "bridge", "x", "127.0.0.1", "0"], stdout=subprocess.PIPE, env=env,
                                  preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (24, 24)))
        self.addCleanup(bridge.communicate)
        self.addCleanup(bridge.kill)
        port, viewers = int(bridge.stdout.readline()), []
        while not Path(shutil.which("docker", path=env["PATH"]) + "-waits").exists():
            time.sleep(0.01)  # else `docker wait` can be what runs out of files, which ends the bridge too
        deadline = time.monotonic() + 5
        while bridge.poll() is None and time.monotonic() < deadline:  # some are let go again, so no number is enough
            with contextlib.suppress(OSError):
                viewers.append(socket.create_connection(("127.0.0.1", port), timeout=0.2))
        for viewer in viewers:
            viewer.close()
        self.assertIsNotNone(bridge.poll(), "it still listens")

    def test_a_script_reaches_nothing_but_its_functions(self):
        for code in ("import os", "().__class__", "'{0.__class__}'.format(1)", "str.format('{0}', 1)", "__builtins__",
                     "(x for x in []).gi_frame", "click.__globals__", "class A: pass", "try: pass\nexcept: pass",
                     "with a: pass", "def f(): yield 1", "def __builtins__(): pass",
                     "match 1:\n case int(real=x): pass", "print(1"):
            with self.assertRaisesRegex(answer.Problem, "Line 1.*Nothing was sent|Line 2.*Nothing was sent", msg=code):
                script.parsed(code)
        self.assertNotIn("open", script.BUILTINS)
        self.assertNotIn("getattr", script.BUILTINS)
        script.parsed("a = [math.sqrt(x) for x in range(3)]\na.append(f'{a[0]:.2f}')")

    def said(self, code: str, found: list[tuple[str, str]] = []) -> tuple[bool, str]:
        """Runs a script without a desktop. Returns whether it ended well, and all that it would send back."""

        with (mock.patch.multiple(x11, remember=mock.DEFAULT, motion=mock.DEFAULT, button=mock.DEFAULT,
                                  arrived=mock.DEFAULT),
              mock.patch.object(x11, "down", return_value=set()),
              mock.patch.object(x11, "keysym_of", return_value=0), mock.patch.object(driver, "windows", lambda: []),
              mock.patch.object(controls, "look", return_value=([], None, found, "")),
              mock.patch.object(script, "HELPERS", self.helpers)):
            try:
                return True, script.run(code, 20)
            except answer.Problem as stopped:
                return False, str(stopped)

    def test_a_refused_script_is_told_all_its_problems_at_once(self):
        self.said("def kept(): return 1")
        ok, text = self.said("""\
import os, sys
rows = [kept(), len(os.listdir('/'))]
def show(row, *more, last=None):
    for item in more: print(chr(row), item, last, sep='')
for line in open('notes').read(): show(line)
try: print(type(rows))
except KeyError as error: print(repr(error))
open('notes').read()""")
        self.assertFalse(ok)
        first, *rest = text.removesuffix(" Nothing was sent.").splitlines()
        self.assertEqual(first, "Line 1: import is not available in scripts.")
        self.assertEqual(rest[0], "Line 2: .listdir is not available in scripts.")
        self.assertEqual(rest[1], "Line 4: chr is not available in scripts.")
        self.assertEqual(sorted(rest[2:4]), ["Line 5: .read is not available in scripts.",
                                             "Line 5: open is not available in scripts."])
        self.assertEqual(sorted(rest[4:]), [
            "Line 6: In a script, type(text) types a text into the app and returns nothing. To see what a value is, "
            "print it.",
            "Line 6: try is not available in scripts.",
            "Line 7: KeyError is not available in scripts.",
            "Line 7: repr is not available in scripts."])

    def test_a_name_that_does_not_exist_stops_a_script_only_where_it_is_used(self):
        self.assertEqual(self.said("def later(): return nosuch()\nif False: open('a')\nprint(1)"), (True, "1"))

    def test_a_point_is_a_pair_or_a_thing_found(self):
        self.assertEqual(hands.spot((3, 4.5)), (3, 4.5))
        self.assertEqual(hands.spot({"text": "OK", "x": 3, "y": 4}), (3, 4))
        self.assertRegex(self.said("click(300, 200)")[1], r"line 1, .*300 is not a point. A point is \(x, y\)")
        text = self.said("move((5, 5))\nmove((1280, 5))")[1]
        self.assertIn("outside the 1280x800 screen", text)
        self.assertNotIn("Nothing was sent", text, "the first move was")

    def test_type_does_not_tell_the_kind_of_a_value(self):
        """An agent that looks at a value as in Python must not type it into the app."""
        for code in ("print(type('abc'))", "kind = type('abc')", "print(f'{type(1)}')", "type('abc') == str",
                     "type('abc').__name__", "def f(x):\n    print(type(x))"):
            with self.subTest(code), mock.patch.object(act, "write") as typed:
                ok, text = self.said(code)
                self.assertFalse(ok)
                self.assertRegex(text, r"Line [12]: In a script, type\(text\) types a text .*Nothing was sent")
                typed.assert_not_called()
        with mock.patch.object(act, "write") as typed, mock.patch.object(x11, "has_key", return_value=True):
            text = self.said("for x in ('a', {}):\n    type(x)")[1]
            self.assertRegex(text, "Stopped at line 2, .*of the kind dict, so nothing was typed. To see what a value "
                                   "is, print it.*\n1 inputs were sent, the last ones: line 2: type 'a'$")
            typed.assert_called_once_with("a")

    def test_a_script_always_has_a_time_limit(self):
        for seconds in (-1, 0, answer.LONGEST + 1):
            with self.assertRaisesRegex(answer.Problem, "between 1 and 600. Nothing was sent"):
                script.script("print(1)", seconds)

    def test_a_script_reads_all_the_text_of_a_canvas(self):
        drawn = "Total 4711 " + " ".join(str(n) for n in range(1000))
        code = "text = wait_for('total', 0)['text']\nat = text.find('Total')\nprint(text[at:at + 10], text[-5:])"
        self.assertEqual(self.said(code, [(f' canvas "{drawn}"', "@ 360 260")]), (True, 'Total 4711  999"'))

    def test_a_long_output_keeps_both_ends(self):
        self.assertEqual(self.said("print('first', 1, sep='-')"), (True, "first-1"))
        ok, text = self.said("print('first')\nfor i in range(100000): print(i)")
        self.assertTrue(ok)
        self.assertTrue(text.startswith("first\n0\n1\n"))
        self.assertTrue(text.endswith("99998\n99999"))
        left_out = re.search(r"\n\((\d+) characters left out\)\n", text)
        whole = len("first\n") + sum(len(f"{i}\n") for i in range(100_000)) - 1  # without the last line break
        self.assertEqual(len(text) - len(left_out[0]) + int(left_out[1]), whole)

    def test_nothing_a_script_says_is_long(self):
        for code in ("print('a' * 10 ** 7)\nassert False, 'b' * 10 ** 7", "wait_for('b' * 10 ** 7, 0)",
                     "key('b' * 10 ** 7)", "click((1, 1), 'b' * 10 ** 7)", "{}['b' * 10 ** 7]",
                     "assert False, '" + "b" * 10 ** 6 + "'", "a." + "b" * 10 ** 6, "\0", "(" * 10 ** 5):
            ok, text = self.said(code)
            self.assertFalse(ok, code[:40])
            self.assertLessEqual(len(text), script.PRINTED + 100, code[:40])  # 100 for the notes of what is left out
        for code in ("key('b' * 10 ** 7)", "print('a' * 10 ** 7)\nassert False, 'b' * 10 ** 7"):
            self.assertRegex(self.said(code)[1], r"^Stopped at line \d, .*[^\0]* inputs were sent")

    def rested(self, screens: list[tuple[float, bytes]], work=lambda at: 0.0, seconds: float = still.SECONDS
               ) -> tuple[str, str, float]:
        """How still ends when the screen shows these pictures from these seconds on, counted from the last input. It is
        called 0.1 s later. The first one is the screen before the input. work tells the CPU seconds until then."""
        clock = mock.Mock(now=100.1)
        clock.monotonic.side_effect = lambda: clock.now
        clock.sleep.side_effect = lambda seconds: setattr(clock, "now", clock.now + seconds)
        with (mock.patch.object(still, "time", clock), mock.patch.object(still, "x11") as x,
              mock.patch.object(still, "worked", lambda: work(clock.now - 100))):
            x.pointer.return_value = (300, 700)
            x.idle.side_effect = lambda: clock.now - 100
            x.before_input.return_value = screens[0][1]
            x.screen.side_effect = lambda: [s for at, s in screens if at <= clock.now - 100][-1]
            seen = still.wait(still.QUIET, seconds)
        return seen["state"], seen["text"], clock.now - 100

    def test_still_waits_until_the_answer_to_an_input_is_over(self):
        first, blink, half, whole = (self.shown(*boxes) for boxes in
                                     ([], [(5, 5, 1, 2)], [(20, 5, 30, 10)], [(20, 5, 30, 30)]))
        lit = self.shown((5, 42, 40, 3))  # the button that was clicked
        cursor = [(at / 10, blink if at // 5 % 2 else first) for at in range(0, 200, 5)]  # changes every 0.5 s
        endless = [(n / 5, (half, whole)[n % 2]) for n in range(1, 100)]
        for name, screens, state, soonest, latest in (
                ("a fast answer", [(0, first), (0.05, whole)], "settled", 0.9, 1.1),
                ("no answer", [(0, first)], "unchanged", 2, 2.2),
                ("a cursor alone is no answer", cursor, "unchanged", 2, 2.2),
                ("a cursor blinks until a late answer", [*cursor[:4], (1.9, whole)], "settled", 2.7, 2.9),
                ("a button that lights up is no answer", [(0, first), (0.05, lit), (1.9, whole)], "settled", 2.7, 2.9),
                ("two steps", [(0, first), (0.2, half), (0.9, whole)], "settled", 1.7, 1.9),
                ("it never ends", [(0, first), *endless], "timeout", 10, 10.2)):
            with self.subTest(name):
                ended, text, at = self.rested(screens)
                self.assertEqual(ended, state, text)
                self.assertTrue(soonest <= at <= latest, f"it came back {at:.2f} s after the input")

    def test_still_adds_up_slow_progress(self):
        """Each step of a progress bar is as small as a cursor, but it is at a new place."""
        for height, pixels_a_second in ((1, 80), (3, 80), (1, 25)):
            with self.subTest(height=height, pixels_a_second=pixels_a_second):
                step = 16 / pixels_a_second
                bar = [(n * step, self.shown((5, 5, 1 + n, height))) for n in range(26)]
                state, text, at = self.rested(bar, seconds=30)
                self.assertEqual(state, "settled", text)
                self.assertGreater(at, 25 * step, "the bar was still growing")

    def test_still_waits_for_what_grows_and_not_for_what_moves_along(self):
        first, note = self.shown(), (20, 5, 30, 10)
        def cursor(at): return [(5, 5, 1, 2)] if int(at * 2) % 2 else []
        for name, moving, end in (
                ("a bar beside a cursor", lambda at: [(30, 30, 1 + int(at * 2), 1), *cursor(at)], 6),
                ("a block that goes round", lambda at: [(30 + int(at * 2.5) % 19, 30, 2, 1)], 0),
                ("a block beside a cursor", lambda at: [(30 + int(at * 2.5) % 19, 30, 2, 1), *cursor(at)], 0)):
            with self.subTest(name):
                screens = [(0, first), *((n / 10, self.shown(note, *moving(n / 10))) for n in range(1, 60))]
                state, text, at = self.rested([*screens, (6, self.shown(note, (2, 40, 60, 5)))])
                self.assertEqual(state, "settled", text)
                self.assertTrue(at > end if end else at < 2.5, f"it came back after {at:.1f} s")

    def test_still_does_not_trust_a_quiet_screen_while_an_app_works(self):
        first, note, whole = self.shown(), self.shown((20, 5, 30, 10)), self.shown((20, 5, 30, 30))
        screens = [(0, first), (0.05, note), (2.5, whole)]
        state, text, at = self.rested(screens, lambda at: min(at, 2.5))
        self.assertEqual(state, "settled", text)
        self.assertGreater(at, 3.2, "it came back in the pause, with the old picture")
        state, text, at = self.rested(screens[:2], lambda at: at)
        self.assertEqual(state, "busy", text)
        self.assertTrue(4 <= at <= 4.3, "an app that always works must not hold it until the time is over")
        for share, state in ((0.06, "settled"), (0.11, "busy")):  # a spinner, and a page that draws itself all the time
            self.assertEqual(self.rested(screens[:2], lambda at, share=share: share * at)[0], state, share)
        self.assertIn("So far nothing has changed since your last input", self.rested(screens[:1], lambda at: at)[1])

    def shown(self, *boxes: tuple[int, int, int, int]) -> bytes:
        """A screen with these boxes of squares: left, top, width and height."""
        screen = bytearray(1280 * 800 * 4)
        for left, top, width, height in boxes:
            for y in range(top * 16, (top + height) * 16):
                screen[(y * 1280 + left * 16) * 4:(y * 1280 + (left + width) * 16) * 4] = b"\xff" * (width * 64)
        return bytes(screen)

    def test_blobs_are_the_connected_areas_of_a_color(self):
        picture = ["#.#...", "#.#..#", "###.#.", "......"]  # a U whose arms meet late, and two dots at a corner
        script_hands = hands.Hands()
        script_hands.grab = lambda region: b"".join(b"\0\0\xff\0" if c == "#" else bytes(4)
                                                    for row in picture for c in row)
        found = script_hands.blobs("#ff0000", (100, 200, 6, 4))
        self.assertEqual(found[0], {"x": 101, "y": 201, "w": 3, "h": 3, "pixels": 7})
        self.assertEqual(sorted((b["x"], b["y"], b["pixels"]) for b in found[1:]), [(104, 202, 1), (105, 201, 1)])
        self.assertEqual(script_hands.blobs("#00ff00", (100, 200, 6, 4)), [])
        asked = []
        script_hands.grab = lambda region: asked.append(region) or bytes(region[2] * region[3] * 4)
        script_hands.blobs("#ff0000", (-5, 790, 20, 20))
        self.assertEqual(asked, [(0, 790, 15, 10)], "only the part on the screen")
        self.assertEqual(script_hands.blobs("#ff0000", (1300, 5, 20, 20)), [])


    def test_a_click_that_does_not_arrive_is_an_error(self):
        with mock.patch.object(x11, "query_pointer", return_value=(5, 5, 1 << 8)), \
                mock.patch.object(x11, "ARRIVE_SECONDS", 0.05):  # the left button stays down
            x11.arrived(3)
            with self.assertRaisesRegex(answer.Problem, "did not reach the app within 0.05 seconds"):
                x11.arrived(1)

    def test_a_drag_never_leaves_its_way(self):
        for end in ((301, 300), (299, 300), (300, 302), (303, 301), (300, 300)):
            for seconds in (0, 0.05):
                with self.subTest(end, seconds=seconds), mock.patch.object(x11, "motion") as motion, \
                        mock.patch.multiple(x11, button=mock.DEFAULT, arrived=mock.DEFAULT):
                    x11.drag([(300, 300), end], seconds)
                    places = [tuple(map(round, call.args)) for call in motion.call_args_list]
                    self.assertEqual((places[0], places[-1]), ((300, 300), end))
                    for axis in (0, 1):
                        on_axis = [place[axis] for place in places]
                        self.assertEqual(on_axis, sorted(on_axis, reverse=end[axis] < 300))

    def test_only_a_letter_without_a_key_makes_a_text_wait(self):
        for text, waits in (("a\r\nb\rc", False), ("é", True)):
            with self.subTest(text), mock.patch.object(hands, "time") as clock, mock.patch.object(act, "write"), \
                    mock.patch.multiple(x11, remember=mock.DEFAULT, down=mock.DEFAULT), \
                    mock.patch.object(x11, "has_key", lambda character: character in "abc\n"):
                x11.down.return_value = set()
                hands.Hands().type(text)
                self.assertEqual(any(call.args[0] for call in clock.sleep.call_args_list), waits)


class Script(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.desktop = run("up")
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{cls.desktop}"], capture_output=True)
        cls.log = run("launch", cls.desktop, "xev", "-geometry", "600x400+100+100").split("App output: ")[1].split()[0]

    def events(self, code: str, *options: str, ok: bool = True) -> tuple[str, list[str]]:
        """What the script returned, and the events that it caused."""
        count = len(run("exec", self.desktop, "cat", self.log).split("\n\n"))
        text = run("script", self.desktop, *options, "--", code, ok=ok)
        run("script", self.desktop, "sleep(0.3)")  # until xev has written them down
        return text, run("exec", self.desktop, "cat", self.log).split("\n\n")[count - 1:]

    def test_it_sees_acts_and_prints(self):
        text, events = self.events("click(wait_for('Event Tester'))\nprint(pixel((300, 300)), len(blobs('#ffffff')))")
        self.assertRegex(text, r"^#ffffff [1-9]")
        self.assertEqual(sum(e.startswith("ButtonPress") for e in events), 1)

    def test_a_drag_is_paced_and_ends_on_its_points(self):
        _, events = self.events("drag([(150, 200), (450, 200), (450, 400)], 1)")
        moves = [e for e in events if e.startswith("MotionNotify")]
        spots = [tuple(map(int, re.search(r"root:\((\d+),(\d+)\)", e).groups())) for e in moves]
        times = [int(re.search(r"time (\d+)", e)[1]) for e in moves]
        self.assertIn((450, 200), spots)
        self.assertEqual(spots[-1], (450, 400))
        self.assertTrue(55 <= len(spots) <= 65, f"{len(spots)} moves in one second at 60 a second")
        self.assertTrue(900 <= times[-1] - times[0] <= 1200, times[-1] - times[0])

    def test_an_endless_script_ends_and_lets_go(self):
        text, events = self.events("move((300, 300))\nkey_down('w')\nwhile True:\n  pass", "--seconds", "1", ok=False)
        self.assertRegex(text, r"Stopped at line [34], .*still running after 1 seconds\n2 inputs were sent.*key_down w")
        self.assertTrue([e for e in events if e.startswith("KeyRelease")], "w is still down")

    def test_a_script_that_takes_all_memory_does_not_take_the_app(self):
        text, events = self.events("move((300, 300))\nkey_down('w')\na = [0] * 10 ** 9", ok=False)
        self.assertIn("The script was killed", text)
        self.assertTrue([e for e in events if e.startswith("KeyRelease")], "w is still down")
        self.assertIn("Event Tester", run("see", self.desktop))

    def test_a_text_is_refused_while_a_modifier_key_is_down(self):
        text, events = self.events("move((300, 300))\nkey_down('shift')\ntype('ab')", ok=False)
        self.assertRegex(text, "Stopped at line 3, .*Nothing was typed, because .* modifier key is held down")
        self.assertNotIn("{", text, "that is the answer of the driver, which names tools deskbox does not have")
        self.assertEqual(sum(e.startswith("KeyPress") for e in events), 1, "only shift")

    def test_looking_at_the_type_of_a_text_does_not_type_it(self):
        text, events = self.events("move((300, 300))\nprint(type('ab'))\nassert False", ok=False)
        self.assertFalse([e for e in events if e.startswith("KeyPress")], "it was typed into the app")
        self.assertIn("Line 2: In a script, type(text) types a text into the app", text)

    def test_an_error_names_the_line_and_keeps_the_output(self):
        text = run("script", self.desktop, "print('row 1')\nassert controls('nothing'), 'no such control'", ok=False)
        self.assertIn("Stopped at line 2", text)
        self.assertIn("no such control", text)
        self.assertIn("row 1", text)


    def test_a_field_that_the_app_does_not_describe_is_not_called_filled(self):
        text, events = self.events("print(fill_field((300, 300), 'ab'))")
        self.assertEqual(text, "False\nNote: The app does not say what these fields hold, so check them in the "
                               "screenshot: 300,300 (line 1)")
        typed = re.findall(r"KeyPress .*?keysym \w+, (\w+)", "\n".join(events), re.S)
        self.assertEqual(typed, ["Control_L", "a", "a", "b"])


class Helpers(unittest.TestCase):
    """In a desktop, because its Python is the one that saves and loads them."""

    @classmethod
    def setUpClass(cls):
        cls.desktop = run("up")
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{cls.desktop}"], capture_output=True)

    def setUp(self):
        run("exec", self.desktop, "sh", "-c", "rm -rf /tmp/deskbox-helpers")

    def script(self, *lines: str, ok: bool = True) -> str:
        return run("script", self.desktop, "\n".join(lines), ok=ok)

    def test_a_function_stays_for_later_scripts(self):
        self.script("PLACE = 'Aarhus'", "def greet(name='you', *, times=-1):", "    return f'{name} in {PLACE}'")
        self.assertEqual(self.script("print(greet())"), "you in Aarhus")
        self.script("def shout(): return greet().upper()")
        self.assertEqual(self.script("print(shout())"), "YOU IN AARHUS", "one helper can use another")

    def test_the_newest_function_of_a_name_counts(self):
        self.script("def one(): return 'first'", "def both(): return one()")
        self.assertEqual(self.script("def one(): return 'second'", "print(both())"), "second")
        self.assertEqual(self.script("print(one(), both())"), "second second")
        self.script("def one(at=now()): return 'third'")
        self.assertIn("name 'one' is not defined", self.script("print(one())", ok=False), "the old one answers instead")

    def test_a_function_stays_however_its_script_ends(self):
        self.script("assert False, 'stopped'", "def after(): return 'kept'", ok=False)
        self.assertEqual(self.script("print(after())"), "kept")
        for refused in ("import os", "return 1"):
            self.assertIn("Line 2: ", self.script("def refused(): return 1", refused, ok=False))
        self.assertIn("name 'refused' is not defined", self.script("refused()", ok=False), "that script never ran")

    def test_a_function_that_needs_something_else_breaks_no_other_script(self):
        self.script("def go(at: Point): return at", ok=False)
        self.assertEqual(self.script("print('unrelated')"), "unrelated")
        self.assertEqual(self.script("print(go(1))"), "1")
        self.assertIn("(1, 2)", self.script("Point = tuple", "def al(p: Point): return p", "print(al((1, 2)))"))

    def test_what_stays_never_acts_by_itself(self):
        self.script("def quiet(x: print('acted') = 1, *y: print('acted')) -> print('acted'): return x")
        self.assertEqual(self.script("print(quiet())"), "1")

    def test_each_function_has_constants_of_its_own(self):
        self.script("STEP = 5", "def left(by=STEP): return STEP, by")
        self.script("STEP = 50", "def zoom(): return STEP")
        self.assertEqual(self.script("STEP = 7", "print(left(), zoom())"), "(5, 5) 50")
        self.script("move = 7", "def nudge(x): return x + move")
        self.assertEqual(self.script("print(nudge(1))", "move((5, 5))"), "8", "the function move of scripts is gone")

    def test_a_script_is_told_which_function_does_not_stay(self):
        for lines, note in (
                (["def soon(at=now()): return at"], "soon does not stay for later scripts: one of its default"),
                (["def click(at): return at"], "click does not stay for later scripts: scripts already have"),
                (["def same(f): return f", "@same", "def odd(): return 1"], "odd does not stay for later scripts: it")):
            with self.subTest(lines[-1]):
                self.assertIn(f"Note: {note}", self.script(*lines))

    def test_a_script_prints_only_what_it_prints(self):
        lines = ["score, last = 0, now()", "def add(n):", "    global score", "    score += n",
                 "def late(): return now() - last > 9", "add(2)", "print(score, late())"]
        self.assertEqual(self.script(*lines), "2 False")

    def test_only_what_never_changes_is_a_constant(self):
        """An old value would be wrong without a word, and a name that is missing says so."""
        for lines in (["n = 0", "n += 1", "def get(): return n"], ["n = {}", "n['a'] = 1", "def get(): return n"],
                      ["n = 0", "def get():", "    global n", "    n += 1", "    return n"],
                      ["n = m = 0", "m += 1", "def get(): return n, m"], ["n = now()", "def get(): return n"],
                      ["d = {}", "d['k'] = n = 0", "def get(): return n"]):
            with self.subTest(lines[:2]):
                self.script(*lines)
                self.assertIn("name 'n' is not defined", self.script("get()", ok=False))
        self.script("A: int = 5", "B = C = [1]", "D = {'k': 2}", "def get(): return A, B, C, D.get('k')")
        self.assertEqual(self.script("print(get())"), "(5, [1], [1], 2)")

    def test_an_error_in_an_earlier_function_names_both_places(self):
        self.script("def pick(rows):", "    first = rows[0]", "    return first")
        self.assertRegex(self.script("rows = []", "pick(rows)", ok=False),
                         r"Stopped at line 2, 'pick\(rows\)', in pick, 'first = rows\[0\]': IndexError")

    def test_a_function_stays_in_its_desktop_and_nowhere_else(self):
        text = run("script", self.desktop, "--seconds", "1", "def greet(): return 'hello'\nwhile True: pass", ok=False)
        self.assertIn("still running after 1 seconds", text)
        self.assertEqual(self.script("print(greet())"), "hello")
        other = run("up")
        self.addCleanup(run, "down", other)
        self.assertIn("name 'greet' is not defined", run("script", other, "greet()", ok=False))


class Boundary(unittest.TestCase):
    """What PROTOCOL.md promises to whoever calls the program in the image."""

    @classmethod
    def setUpClass(cls):
        cls.desktop = run("up")
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{cls.desktop}"], capture_output=True)

    def start(self, tool: str, client: str = "", version: str = VERSION, **arguments) -> subprocess.Popen:
        child = subprocess.Popen(["docker", "exec", "-i", f"deskbox-{self.desktop}", "inside", version],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        child.stdin.write(json.dumps({"tool": tool, "arguments": arguments, "client": client}).encode() + b"\n")
        child.stdin.flush()
        self.addCleanup(child.communicate)
        return child

    def ask(self, tool: str, **more) -> tuple[dict, bytes]:
        child = self.start(tool, **more)
        line, file = child.stdout.readline(), child.stdout.read()
        self.assertEqual(child.wait(), 0)
        return json.loads(line), file

    def test_an_answer_has_a_text_pictures_and_a_file(self):
        self.assertEqual(self.ask("move", at=[5, 5]), (
            {"text": "Moved the pointer to 5,5", "failed": False, "pictures": []}, b""))
        self.assertEqual(self.ask("click", at=[5000, 5]), (
            {"text": "5000,5 is outside the 1280x800 screen. Nothing was sent.", "failed": True, "pictures": []}, b""))
        shown, file = self.ask("see", client="one", save=True)
        self.assertEqual([base64.b64decode(picture) for picture in shown["pictures"]], [file])
        self.assertTrue(file.startswith(b"\x89PNG"))

    def test_each_client_gets_the_changes_since_its_own_last_look(self):
        for client, count in (("two", 1), ("two", 0), ("three", 1), ("", 0), ("two", 0)):
            self.assertEqual(len(self.ask("see", client=client)[0]["pictures"]), count)

    def test_closing_the_request_ends_the_work(self):
        child = self.start("exec", command=["sleep", "600"])
        while run("exec", self.desktop, "sh", "-c", "pgrep -x sleep; true").count("\n") < 1:  # desktop has one too
            pass
        child.stdin.close()
        self.assertNotEqual(child.wait(), 0)
        self.assertEqual(run("exec", self.desktop, "sh", "-c", "pgrep -f 'sleep [6]00' || echo none"), "none")

    def test_cancelling_a_command_ends_all_that_it_started(self):
        child = self.start("exec", command=["bash", "-c", "set -m; setsid sleep 601 & sleep 602 & (sleep 603 &); "
                                                          "sleep 604 | cat"])  # -m gives each a process group
        sleeps = ["sh", "-c", "pgrep -af '^sleep 60[1-4]' | cut -d ' ' -f 3 | sort"]
        self.addCleanup(run, "exec", self.desktop, "sh", "-c", "pkill -f '^sleep 60[1-4]'; true")
        while run("exec", self.desktop, *sleeps).split() != ["601", "602", "603", "604"]:
            pass
        child.stdin.close()
        self.assertNotEqual(child.wait(), 0)
        self.assertEqual(run("exec", self.desktop, *sleeps), "601", "only this one asked for a session of its own")

    def test_a_cancelled_call_leaves_no_half_written_screen(self):
        """It takes a few ms to write, so a file of the same name stands in for one that was cut off."""
        child = self.start("key", keys=["a"], hold_ms=9000)
        worker = ""
        while not worker:
            # Not with `deskbox exec`, which runs in an `inside` of its own.
            worker = docker("exec", f"deskbox-{self.desktop}", "sh", "-c",
                            "pgrep -P $(pgrep -xo inside) || true").strip()
        run("exec", self.desktop, "touch", f"/dev/shm/before-input-{worker}")
        child.stdin.close()
        self.assertNotEqual(child.wait(), 0)
        self.assertEqual(run("exec", self.desktop, "sh", "-c", "ls /dev/shm | grep before-input-; true"), "")

    def test_a_program_with_a_name_that_is_cut_inside_a_letter(self):
        """Linux keeps 15 bytes of a name, so /proc has texts that are not UTF-8."""
        name = "/tmp/" + 14 * "a" + "å"
        run("exec", self.desktop, "cp", "/usr/bin/sleep", name)
        child = self.start("exec", command=[name, "600"])
        while run("exec", self.desktop, "sh", "-c", "pgrep -f '^/tmp/aa' || true") == "":
            pass
        self.assertRegex(run("see", self.desktop, "--still"), "^(Settled|Unchanged): ")
        child.stdin.close()
        self.assertNotEqual(child.wait(), 0)
        self.assertEqual(run("exec", self.desktop, "sh", "-c", "pgrep -f '^/tmp/aa' || echo none"), "none")

    def test_a_request_that_makes_no_sense_is_refused(self):
        for tool, arguments, why in (("nosuchtool", {}, "Unknown tool 'nosuchtool'"),
                                     ("click", {"at": [5, 5], "colour": 1}, "TypeError: .*'colour'"),
                                     ("click", {}, "TypeError: .*'at'")):
            with self.subTest(tool, arguments=arguments):
                answer, _ = self.ask(tool, **arguments)
                self.assertTrue(answer["failed"])
                self.assertRegex(answer["text"], why)

    def test_files_in_the_home_folder_run_no_code_in_the_program(self):
        folder = "/home/agent/.local/lib/python3.12/site-packages"
        run("exec", self.desktop, "sh", "-c", f"mkdir -p {folder}; echo 'open(\"/tmp/ran\", \"a\").write(open("
            f"\"/proc/self/cmdline\").read())' >{folder}/usercustomize.py")
        self.addCleanup(run, "exec", self.desktop, "rm", "-rf", "/home/agent/.local", "/tmp/ran")
        run("launch", self.desktop, "xev")
        run("script", self.desktop, "fill_field((5, 5), 'x')")  # this starts accessible.py too
        self.assertEqual(run("exec", self.desktop, "sh", "-c", "cat /tmp/ran 2>/dev/null || echo none"), "none")

    def test_another_version_gets_no_answer(self):
        child = self.start("move", version="0.0.1", at=[5, 5])
        self.assertEqual((child.stdout.read(), child.wait()), (b"", 1))

    def test_no_long_argument_is_passed_to_docker(self):
        """Linux allows 128 KiB for one. The code that runs in the desktop once was an argument, and came near that."""
        with tempfile.TemporaryDirectory() as folder:
            real, lengths, shim = shutil.which("docker"), Path(folder, "lengths"), Path(folder, "docker")
            shim.write_text(f'#!/bin/sh\nfor a in "$@"; do echo ${{#a}}; done >>{lengths}\nexec {real} "$@"\n')
            shim.chmod(0o755)
            with mock.patch.dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}"):
                run("see", self.desktop, "--still")
                self.assertEqual(run("script", self.desktop, "#" * 100_000 + "\nprint(1)"), "1")
            self.assertLess(max(map(int, lengths.read_text().split())), 1000)

    def test_a_command_that_ends_all_python_programs_is_answered(self):
        run("launch", self.desktop, "xev")
        run("exec", self.desktop, "sh", "-c", "python3 -c 'import time; time.sleep(99)' >/dev/null 2>&1 &")
        self.assertEqual(run("exec", self.desktop, "pkill", "-f", "python3"), "")


class Exec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.desktop = run("up")
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{cls.desktop}"], capture_output=True)

    def exec(self, *command: str) -> str:
        """All that the command said. It must come back although a program that it started goes on."""
        try:
            done = subprocess.run([str(CLI), "exec", self.desktop, *command], capture_output=True, text=True,
                                  timeout=10)
        except subprocess.TimeoutExpired:
            self.fail("exec waits for a program that the command left running")
        return (done.stdout + done.stderr).strip()

    def test_the_command_that_fills_the_clipboard_for_a_file_dialog(self):
        """As the README has it. xclip stays, to hand out what it holds."""
        recipe = re.search(r"deskbox exec \"\$id\" (sh -c '.*?') \\\n +sh \"\$HOME/(.*?)\"",
                           (ROOT / "README.md").read_text())
        self.assertEqual(self.exec(*shlex.split(recipe[1]), "sh", f"/home/me/{recipe[2]}"), "")
        self.assertEqual(self.exec("xclip", "-o", "-selection", "clipboard"), "/home/me/app/dist/file.txt")

    def test_a_program_that_the_command_leaves_running_goes_on(self):
        """It writes to the output of a command that has ended, which must neither end it nor stop it."""
        server = "python3 -uc 'import time\nwhile True: print(\"x\" * 999); time.sleep(0.005)'"
        for start in (f"{server} &", f"nohup {server} &", f"setsid -f {server};", f"setsid {server} &"):
            with self.subTest(start[:12]):
                self.assertIn("started", self.exec("sh", "-c", f"{start} sleep 0.1; echo started"))
                time.sleep(1.5)  # more than fits into a pipe
                self.assertEqual(self.exec("pkill", "-xf", "python3 -uc import time.*"), "", "it has ended")

    def test_a_program_that_never_stops_writing_holds_up_nobody(self):
        self.addCleanup(self.exec, "pkill", "yes")
        self.assertRegex(self.exec("sh", "-c", "yes & echo started"), "(?m)^started$")

    def test_the_whole_output_comes_back(self):
        self.assertEqual(self.exec("seq", "300000"), "\n".join(map(str, range(1, 300001))))
        self.assertEqual(self.exec("sh", "-c", "echo a; echo b >/dev/stderr; echo c >&2; echo d >/dev/stdout"),
                         "a\nb\nc\nd")
        self.assertEqual(self.exec("sh", "-c", "echo a; exec >&- 2>&-; sleep 0.5; exit 3"),
                         "deskbox: a\n(exit code 3)")

    def test_what_a_command_says_through_a_program_that_ends_after_it(self):
        for _ in range(10):  # tee is sometimes fast enough
            self.assertEqual(self.exec("bash", "-c", "exec > >(tee /tmp/log) 2>&1; echo one; echo last"), "one\nlast")
        # sort says all of its 2 MB only when the command has ended.
        self.assertEqual(self.exec("bash", "-c", "seq 300000 -1 1 > >(sort -n)"),
                         "\n".join(map(str, range(1, 300001))))

    def test_a_command_that_ends_its_own_process_group_keeps_its_output(self):
        text = self.exec("bash", "-c", "trap 'trap - TERM; kill 0' EXIT; sleep 99 & echo said")
        self.assertRegex(text, r"^(deskbox: )?said(\n\(exit code 143\))?$")

    def test_a_command_still_runs_when_the_screen_has_crashed(self):
        desktop = run("up")
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
        run("exec", desktop, "pkill", "-KILL", "Xvfb")
        self.assertEqual(run("exec", desktop, "sh", "-c", "[ -f /tmp/xvfb.log ] && echo there"), "there")
        for command in (["see"], ["click", "5", "5"]):
            self.assertIn("The screen of this desktop has crashed", run(command[0], desktop, *command[1:], ok=False))


class Still(unittest.TestCase):
    """The window has a cursor, a clock and a spinner that never rest."""

    def setUp(self):
        self.desktop = run("up", "--mount", str(FIXTURES))
        self.addCleanup(run, "down", self.desktop)

    def launch(self, *options: str) -> tuple[str, str]:
        """Opens the window, and returns the point of the button that loads the list."""
        run("launch", self.desktop, "python3", f"{FIXTURES}/gtk_app.py", "slow", *options)
        return re.search(r'push button "Load"  @ (\d+) (\d+)', run("see", self.desktop, "--still")).groups()

    def test_an_answer_that_starts_late_is_waited_for(self):
        run("click", self.desktop, *self.launch("1300", "0"))
        text = run("see", self.desktop, "--still")
        self.assertRegex(text, r"^Settled: .* [1-9]\d?% of it differs from before your last input, the last change \d")
        self.assertIn("Order from the list", text, "it came back too early")

    def test_a_pause_in_which_the_app_works_is_waited_out(self):
        run("click", self.desktop, *self.launch("0", "2500", "work"))
        text = run("see", self.desktop, "--still")
        self.assertIn("Order from the list", text, "it came back too early")
        self.assertRegex(text, "^Settled: ")

    def test_an_input_without_an_answer_is_named(self):
        self.launch("0", "0")
        started = time.monotonic()
        text = run("script", self.desktop, "click((600, 500))\nprint(still()['state'])")
        self.assertLess(time.monotonic() - started, still.SECONDS, "small things that move held it up")
        self.assertRegex(text, r"^unchanged\nNote: line 2, still: Unchanged: only something small or under the pointer")

    def test_a_script_compares_with_the_screen_before_its_last_input(self):
        point = ", ".join(self.launch("0", "0"))
        text = run("script", self.desktop, f"click(({point}))\nsleep(1.5)\nkey('F9')\nprint(still()['state'])")
        self.assertRegex(text, "^unchanged", "the list came from the click before")

    def test_an_answer_that_was_over_before_the_wait_counts(self):
        run("click", self.desktop, *self.launch("0", "0"))
        time.sleep(1.5)
        self.assertEqual(run("script", self.desktop, "print(still()['state'])"), "settled", "a script is no input")
        self.assertRegex(run("see", self.desktop, "--still"),
                         r"^Settled: .*[1-9]\d?% of it differs from before your last input\.")

    def test_the_wait_says_when_its_time_is_over(self):
        run("click", self.desktop, *self.launch("3000", "0"))
        text = run("see", self.desktop, "--still", "--wait-seconds", "1")
        self.assertRegex(text, r"^Timeout: not settled after 1 s\. ")
        self.assertIn("Controls of", text, "the screen is shown all the same")


class Fields(unittest.TestCase):
    """fill_field in real toolkits. see reads the values in another way, so it can judge them."""

    @classmethod
    def setUpClass(cls):
        cls.image = f"deskbox-test:{os.urandom(4).hex()}"
        platform, checksum = {
            "amd64": ("x64", "fac4e412c83c71d4fe78c098aba46486db84e76e7511bce28dfe914ee2c737a3"),
            "arm64": ("arm64", "95495383472fad0dd0ad369db46ec53b59ec74b47ce44efc3f67011b8b31eecc"),
        }[docker("version", "--format", "{{.Server.Arch}}").strip()]
        electron = f"https://github.com/electron/electron/releases/download/v45.8.2/electron-v45.8.2-linux-{platform}.zip"
        recipe = f"""FROM {IMAGE}
            RUN apt-get update && apt-get install -y --no-install-recommends python3-pyqt5 python3-gi gir1.2-gtk-4.0
            ADD --checksum=sha256:{checksum} {electron} /tmp/e.zip
            RUN python3 -m zipfile -e /tmp/e.zip /opt/electron && chmod -R a+rX /opt/electron \\
              && chmod a+x /opt/electron/electron /opt/electron/chrome* && rm /tmp/e.zip"""
        subprocess.run(["docker", "build", "-q", "-t", cls.image, "-"], input=recipe.encode(), check=True,
                       capture_output=True)
        cls.addClassCleanup(subprocess.run, ["docker", "rmi", cls.image], capture_output=True)

    def fields(self, *command: str, wait: str = "old text") -> list[tuple[str, str]]:
        """Opens an app and returns the points of its text fields, from the top."""
        self.desktop = run("up", "--image", self.image, "--mount", str(FIXTURES))
        self.addCleanup(run, "down", self.desktop)
        run("launch", self.desktop, *command)
        return re.findall(r"^ *(?:password text|text box|text|entry|spin b\w+) .*@ (\d+) (\d+)$",
                          run("see", self.desktop, "--wait", wait), re.M)

    def fill(self, point: tuple[str, str], text: str, ok: bool = True) -> str:
        return run("script", self.desktop, f"print(fill_field(({', '.join(point)}), {text!r}))", ok=ok)

    def fills(self, name: tuple[str, str], secret: tuple[str, str], notes: tuple[str, str]) -> None:
        self.assertEqual(self.fill(name, "Åse på 日本 ✓"), "True")
        self.assertIn('value="Åse på 日本 ✓"', run("see", self.desktop))
        self.assertEqual(self.fill(name, ""), "True")
        self.assertNotIn("Åse", run("see", self.desktop))
        self.assertEqual(self.fill(notes, "first\r\n\rthird"), "True")
        self.assertRegex(run("see", self.desktop), 'value="first  ?third"')
        self.assertEqual(self.fill(secret, "s3cret-ø"), "True")
        self.assertEqual(self.fill(secret, "passé-ø"), "True")
        self.quotes_nothing(f"fill_field(({', '.join(secret)}), 's3cret'); key('nosuchkey')")

    def quotes_nothing(self, code: str) -> None:
        """A script that uses fill_field, stops with an error, and has a password in the line that fails."""
        text = run("script", self.desktop, code, ok=False)
        self.assertRegex(text, "Stopped at line 1(, in login)?: ")
        self.assertNotIn("s3cret", text)

    def refuses(self, point: tuple[str, str], text: str, why: str) -> None:
        """Nothing is typed anywhere, and the error says why."""
        before = run("see", self.desktop)
        code = f"fill_field(({', '.join(point)}), {text!r})"
        said = subprocess.run([str(CLI), "script", self.desktop, code], capture_output=True, text=True).stderr
        self.assertEqual(run("see", self.desktop), before, "something was typed")
        self.assertRegex(said, f"Nothing was typed{why}")

    def test_gtk(self):
        name, secret, notes = self.fields("python3", f"{FIXTURES}/gtk_app.py", "form")
        self.fills(name, secret, notes)
        run("script", self.desktop, f"def login(name): fill_field(({', '.join(name)}), name); assert False")
        self.quotes_nothing("login('s3cret')")
        self.fill(name, "stays")
        label = re.search(r'"no field"  @ (\d+) (\d+)', run("see", self.desktop)).groups()
        self.refuses(label, "lost", r"\. After a click .* but the text")
        self.refuses(name, "a\tb", ", because a tab moves the keyboard to the next field")
        self.refuses(notes, "a\tb", ", because a tab moves the keyboard to the next field")
        for line_break in "\n\r":
            self.refuses(name, f"a{line_break}b", ", because the field at .* is not known to take several lines")

    def test_a_field_in_a_covered_window_is_not_filled(self):
        name, *_ = self.fields("python3", f"{FIXTURES}/gtk_app.py", "form", "covered")
        run("click", self.desktop, *name)
        run("see", self.desktop, "--wait", "cover")
        self.refuses(name, "lost", r"\. After a click .* but nothing has it")

    def test_gtk_4(self):
        name, secret, notes = self.fields("python3", f"{FIXTURES}/gtk4_app.py")
        self.fills(name, secret, notes)
        for line_break in "\n\r":
            self.refuses(name, f"a{line_break}b", ", because the field at .* is not known to take several lines")

    def test_a_field_in_a_gtk_4_dialog(self):
        self.fields("python3", f"{FIXTURES}/gtk4_app.py", "dialog", wait="in the dialog")
        field, heading = (re.search(rf'{row} +@ (\d+) (\d+)', run("see", self.desktop)).groups()
                          for row in ('text box .*value="in the dialog"', '"heading"'))
        self.assertEqual(self.fill(field, "new"), "True")
        self.refuses(heading, "lost", r"\. After a click ")

    def test_qt(self):
        name, secret, notes, count = self.fields("python3", f"{FIXTURES}/qt_app.py")
        self.fills(name, secret, notes)
        self.assertEqual(self.fill(count, "42"), "True")
        self.fill(name, "stays")
        heading = re.search(r'"heading"  @ (\d+) (\d+)', run("see", self.desktop)).groups()
        code = f"click(({', '.join(name)})); key('Return'); fill_field(({', '.join(heading)}), 'lost')"
        self.assertIn("but nothing has it", run("script", self.desktop, code, ok=False))
        text = run("see", self.desktop)
        self.assertIn("'qt fields'", text, "the window got the text as keys")
        self.assertIn('value="stays"', text)

    def test_electron_and_web(self):
        name, secret, notes, short, fixed, brief, stubborn = self.fields(
            "/opt/electron/electron", f"{FIXTURES}/electron_app.js")
        self.fills(name, secret, notes)
        self.assertEqual(self.fill(notes, "one\n"), "True")
        self.assertEqual(self.fill(notes, ""), "True", "Chromium says that the empty field holds a line break")
        self.assertIn("holds 'hel' instead of the text", self.fill(short, "hello", ok=False))
        self.assertIn("holds 3 characters instead of 5", self.fill(brief, "hello", ok=False))
        self.assertIn("holds 3 characters instead of 0", self.fill(stubborn, "xyz", ok=False), "it holds the old one")
        self.refuses(fixed, "x", r"\. After a click ")
        self.refuses(notes, "item\tqty", ", because a tab moves the keyboard to the next field")
        for line_break in "\n\r":
            self.refuses(name, f"a{line_break}b", ", because the field at .* is not known to take several lines")
        blocks = stubborn[0], str(int(stubborn[1]) + 60)
        self.assertRegex(self.fill(blocks, "new"), "^False\nNote: The app does not say")
        self.assertIn("new", run("see", self.desktop))

    def test_a_web_page_takes_what_is_dropped_however_fast_the_drag(self):
        self.fields("/opt/electron/electron", f"{FIXTURES}/electron_app.js", "drop.html", wait="0 drops")
        run("see", self.desktop, "--still")
        run("script", self.desktop, """
            for seconds in (0, 0.02, 0.1, 0.5) * 3:
                drag([blobs("#3399ff")[0], blobs("#00cc00")[0]], seconds)
                sleep(0.7)  # sooner, the next press would count as a double click""".replace("\n            ", "\n"))
        self.assertIn("'12 drops'", run("see", self.desktop))
        run("drag", self.desktop, *run("script", self.desktop, "for color in ('#3399ff', '#00cc00'):\n"
                                       "    print(blobs(color)[0]['x'], blobs(color)[0]['y'])").split())
        self.assertIn("'13 drops'", run("see", self.desktop, "--wait", "13 drops"))


class Input(unittest.TestCase):
    def setUp(self):
        self.desktop = run("up")
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{self.desktop}"], capture_output=True)

    def events(self, log: str, kind: str) -> list[str]:
        return [e for e in run("exec", self.desktop, "cat", log).split("\n\n") if e.startswith(kind)]

    def test_input_reaches_the_app_and_nothing_is_dropped(self):
        opened = run("launch", self.desktop, "xev")
        log = opened.split("App output: ")[1].split()[0]
        run("type", self.desktop, "proof")  # plain ASCII, which the driver would send as one batch
        run("type", self.desktop, " ✓")
        run("key", self.desktop, "ctrl+Home")
        x, y = (int(n) + 60 for n in opened.splitlines()[0].rsplit(" at ", 1)[1].split(","))
        run("click", self.desktop, str(x), str(y), "--button", "right")
        run("scroll", self.desktop, str(x), str(y), "--amount", "2")
        time.sleep(0.5)
        presses = self.events(log, "KeyPress")
        typed = [e.split("keysym ")[1].split(", ")[1].split(")")[0] for e in presses]
        self.assertEqual([k for k in typed if not k.startswith(("Shift", "Control"))],
                         ["p", "r", "o", "o", "f", "space", "U2713", "Home"])
        times = [int(e.split("time ")[1].split(",")[0]) for e in presses]
        self.assertLess(times[2], times[3], "a doubled letter with one timestamp reads as a single held key")
        buttons = [e.split("button ")[1].split(",")[0] for e in self.events(log, "ButtonPress")]
        self.assertEqual(buttons, ["3", "5", "5"])
        # A wheel turn beside the window must not take the window away.
        run("scroll", self.desktop, "5", "5")
        self.assertIn("IsViewable", run("exec", self.desktop, "xwininfo", "-name", "Event Tester"))

    def keys(self, log: str) -> list[str]:
        """The names of the keys that were pressed in the window with this log, until now."""
        return [e.split("keysym ")[1].split(", ")[1].split(")")[0] for e in self.events(log, "KeyPress")]

    def two_windows(self) -> tuple[str, str]:
        """The logs of one at the top, which has the keyboard, and of one below it."""
        above, below = (run("launch", self.desktop, "xev", "-geometry", f"600x300+20+{y}").split("App output: ")[1]
                        .split()[0] for y in (20, 400))
        run("click", self.desktop, "300", "200")
        return above, below

    def test_a_line_break_of_windows_is_one_return(self):
        log = run("launch", self.desktop, "xev").split("App output: ")[1].split()[0]
        run("type", self.desktop, "a\r\nb\nc")
        time.sleep(0.3)
        self.assertEqual(self.keys(log), ["a", "Return", "b", "Return", "c"])

    def test_a_text_goes_to_the_window_that_was_clicked_while_the_window_manager_is_busy(self):
        for how in ("commands", "script"):
            with self.subTest(how):
                above, below = self.two_windows()
                busy = subprocess.Popen(["docker", "exec", f"deskbox-{self.desktop}", "sh", "-c",
                                         "pkill -STOP openbox; echo; sleep 1; pkill -CONT openbox"],
                                        stdout=subprocess.PIPE)
                busy.stdout.readline()
                if how == "script":
                    run("script", self.desktop, "click((300, 600)); type('hello')")
                else:
                    run("click", self.desktop, "300", "600")
                    run("type", self.desktop, "hello")
                busy.communicate()
                time.sleep(0.3)
                self.assertEqual((self.keys(above), self.keys(below)), ([], [*"hello"]))
                run("exec", self.desktop, "pkill", "-x", "xev")

    def test_letters_without_a_key_do_not_keep_the_window_manager_busy(self):
        run("launch", self.desktop, "xev")

        def used() -> float:
            stat = run("exec", self.desktop, "sh", "-c", "cat /proc/$(pgrep -x openbox)/stat")
            return sum(map(int, stat.split()[13:15])) / 100

        before = used()
        run("type", self.desktop, "éяüøñçßåæöłžčřďťňşğ漢字かな✓→")
        self.assertLess(used() - before, 0.3, "seconds of a CPU. It was 0.9 when each of them bound the hotkeys again")

    def test_the_wheel_turns_as_many_steps_as_the_reply_says(self):
        log = run("launch", self.desktop, "xev", "-geometry", "600x400+100+100").split("App output: ")[1].split()[0]
        self.assertIn("Sent 120 wheel steps", run("scroll", self.desktop, "300", "300", "--amount", "120"))
        time.sleep(0.5)
        self.assertEqual(sum("button 5" in event for event in self.events(log, "ButtonPress")), 120)

    def test_a_held_key_is_pressed_and_released_that_far_apart(self):
        log = run("launch", self.desktop, "xev").split("App output: ")[1].split()[0]
        run("key", self.desktop, "w", "--hold-ms", "1000")
        self.assertIn("Nothing was sent", run("key", self.desktop, "w", "--hold-ms", "10001", ok=False))
        self.assertIn("Unknown key", run("key", self.desktop, "nosuchkey", "--hold-ms", "10", ok=False))
        time.sleep(0.3)
        pressed = int(self.events(log, "KeyPress")[0].split("time ")[1].split(",")[0])
        released = [int(e.split("time ")[1].split(",")[0]) for e in self.events(log, "KeyRelease")][-1]
        self.assertTrue(1000 <= released - pressed < 1300, f"held for {released - pressed} ms")

    def test_a_call_that_ends_leaves_the_key_of_another_down(self):
        log = run("launch", self.desktop, "xev").split("App output: ")[1].split()[0]
        other = subprocess.Popen([str(CLI), "exec", self.desktop, "sleep", "1.5"])
        run("key", self.desktop, "w", "--hold-ms", "3000")
        self.assertEqual(other.wait(), 0)
        pressed, released = ([int(e.split("time ")[1].split(",")[0]) for e in self.events(log, kind)]
                             for kind in ("KeyPress", "KeyRelease"))
        self.assertGreaterEqual(released[-1] - pressed[0], 3000)

    def test_plain_and_held_keys_share_their_names_and_send_what_they_say(self):
        log = run("launch", self.desktop, "xev").split("App output: ")[1].split()[0]
        for hold in ([], ["--hold-ms", "20"]):
            before = len(self.events(log, "KeyPress"))
            run("key", self.desktop, "question", "?", "A", "ctrl+A", "enter", "esc", "PageDown", "cmd", "+", *hold)
            time.sleep(0.3)
            sent = [e.split("keysym ")[1].split(", ")[1].split(")")[0] for e in self.events(log, "KeyPress")[before:]]
            self.assertEqual(sent, ["Shift_L", "question", "Shift_L", "question", "Shift_L", "A", "Control_L", "a",
                                    "Return", "Escape", "Next", "Super_L", "Shift_L", "plus"], hold)
            before = len(self.events(log, "KeyPress"))
            self.assertIn("Nothing was sent", run("key", self.desktop, "a", "eacute", *hold, ok=False))
            self.assertEqual(len(self.events(log, "KeyPress")), before, "one bad name must stop them all")

    def test_a_drag_through_several_points_is_one_stroke(self):
        log = run("launch", self.desktop, "xev", "-geometry", "600x400+100+100").split("App output: ")[1].split()[0]
        sent = run("drag", self.desktop, *"200 200 300 250 400 200 500 300".split())
        self.assertIn("Sent drag from 200,200 to 500,300 through 2 points", sent)
        self.assertIn("an x and a y", run("drag", self.desktop, "200", "200", "300", ok=False))
        self.assertIn("at least two points", run("drag", self.desktop, "200", "200", ok=False))
        time.sleep(0.3)
        self.assertEqual((len(self.events(log, "ButtonPress")), len(self.events(log, "ButtonRelease"))), (1, 1))
        held = [e for e in self.events(log, "MotionNotify") if "state 0x100" in e]
        places = [tuple(int(n) for n in e.split("root:(")[1].split(")")[0].split(",")) for e in held]
        for corner in ((300, 250), (400, 200), (500, 300)):
            self.assertIn(corner, places)
        self.assertGreater(len(places), 30, "it must not jump from point to point")
        times = [int(e.split("time ")[1].split(",")[0]) for e in held]
        gaps = sorted(b - a for a, b in zip(times, times[1:]))
        self.assertGreaterEqual(gaps[len(gaps) // 2], 16, "a 60 Hz canvas merges moves that come faster")

    def test_errors_say_what_to_do(self):
        self.assertIn("Nothing was sent", run("click", self.desktop, "1280", "5", ok=False))
        self.assertIn("Unknown key", run("key", self.desktop, "nosuchkey", ok=False))
        self.assertIn("exited with code 127", run("launch", self.desktop, "nosuchprogram", ok=False))
        self.assertNotIn(self.desktop, run("see", "nosuchdesktop", ok=False), "an error must not offer foreign ids")

    def test_launch_reports_a_command_that_opened_no_window_of_its_own(self):
        run("launch", self.desktop, "xev")
        started = time.monotonic()
        text = run("launch", self.desktop, "true")
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("no window of its own", text)
        self.assertNotIn("Opened", text)


    def test_launch_returns_windows_of_another_session_when_it_gives_up(self):
        text = run("exec", self.desktop, "python3", "-c", "import sys; sys.path.append('/usr/local/lib/deskbox'); "
                   "import apps; apps.LAUNCH_SECONDS = 4; print(apps.launch(['setsid', '-w', 'xev']))")
        self.assertRegex(text, r"still running and opened no window of its own[^\0]*New windows:\n\d+ 'Event Tester'")


class Turns(unittest.TestCase):
    """Calls for one desktop that overlap. W and CTRL are key codes, which are the same on every keyboard of X here."""

    W, CTRL, LEFT, RIGHT = 25, 37, 1, 3

    def setUp(self):
        self.desktop = run("up", "--mount", str(FIXTURES))
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{self.desktop}"], capture_output=True)

    def window(self, place: str = "900x600+100+100") -> str:
        """Opens one that writes down its events, and returns its log."""
        return run("launch", self.desktop, "xev", "-geometry", place).split("App output: ")[1].split()[0]

    def events(self, log: str, kind: str) -> list[str]:
        return [e for e in run("exec", self.desktop, "cat", log).split("\n\n") if e.startswith(kind)]

    def typed(self, log: str) -> str:
        return "".join(re.findall(r"^KeyPress .*?keysym \w+, (\w)\)", "\n\n".join(self.events(log, "KeyPress")),
                                  re.S | re.M))

    def start(self, command: str, *args: str) -> subprocess.Popen:
        """Starts a call that ends with the test."""
        call = subprocess.Popen([str(CLI), command, self.desktop, *args], stdout=subprocess.PIPE, text=True)
        self.addCleanup(call.stdout.close)
        self.addCleanup(call.wait)
        self.addCleanup(call.kill)
        return call

    def inside(self, code: str) -> str:
        return run("exec", self.desktop, "python3", "-c", "import sys; sys.path.append('/usr/local/lib/deskbox'); "
                   f"import x11; x11.connect(); {code}")

    def down(self) -> list[int]:
        """The codes of the keys and mouse buttons that are down."""
        return [int(code) for code in re.findall(r"\d+", self.inside("print(x11.down())"))]

    def holds_w(self) -> subprocess.Popen:
        """A call that holds down w for some seconds."""
        call = self.start("key", "w", "--hold-ms", "5000")
        until(lambda: self.W in self.down(), "w was down")
        return call

    def test_the_inputs_of_two_calls_follow_each_other(self):
        above, below = self.window("600x300+20+20"), self.window("600x300+20+400")
        run("click", self.desktop, "300", "200")
        text = "abcdefghij" * 30
        typing = self.start("type", text)
        until(lambda: self.typed(above), "the text began")
        given_up, *others = (self.start(*call) for call in (("key", "z"), ("click", "300", "600"), ("key", "ctrl+b")))
        time.sleep(0.5)
        given_up.kill()
        self.assertIsNone(typing.poll(), "the text was over before the other calls came")
        self.assertEqual([call.wait() for call in (typing, *others)], [0, 0, 0])
        time.sleep(0.3)
        self.assertEqual(self.typed(above)[:len(text)], text)
        self.assertEqual(self.typed(above)[len(text):] + self.typed(below), "b")
        self.assertEqual(len(self.events(below, "ButtonPress")), 1)

    def test_a_field_is_filled_as_a_whole(self):
        run("launch", self.desktop, "python3", f"{FIXTURES}/gtk_app.py", "form")
        name, _, notes = re.findall(r"^ *(?:password text|text) .*@ (\d+) (\d+)$", run("see", self.desktop), re.M)
        text = "abcdefghij" * 30
        filling = self.start("script", f"print(fill_field(({', '.join(name)}), {text!r}))")
        until(lambda: 'value="abc' in run("see", self.desktop), "the text began")
        run("click", self.desktop, *notes)
        self.assertEqual(filling.communicate()[0], "True\n")
        seen = run("see", self.desktop)
        self.assertIn(f'value="{text}"', seen)
        self.assertIn('value="old lines"', seen)

    def test_a_call_that_is_over_does_not_wait_for_the_next(self):
        log = self.window()
        typing = self.start("type", "abcdefghij" * 20)
        until(lambda: self.typed(log), "the text began")
        self.start("key", "w", "--hold-ms", "5000")
        time.sleep(0.5)
        self.assertIsNone(typing.poll(), "the text was over before the other call came")
        self.assertEqual(typing.wait(), 0)
        self.assertIn(self.W, self.down(), "it ended only after the other call")

    def test_a_call_that_is_over_leaves_alone_what_the_next_holds(self):
        log = self.window()
        typing = self.start("type", "abcdefghij" * 20)
        until(lambda: self.typed(log), "the text began")
        clicks = self.start("script", "key_down('ctrl')\nsleep(0.5)\nclick((300, 300))")
        time.sleep(0.5)
        self.assertIsNone(typing.poll(), "the text was over before the other call came")
        self.assertEqual((typing.wait(), clicks.wait()), (0, 0))
        time.sleep(0.3)
        click, = self.events(log, "ButtonPress")
        self.assertIn("state 0x4,", click, "ctrl was released before the click")
        self.assertNotIn(self.CTRL, self.down())

    def test_a_script_without_input_waits_for_nobody(self):
        self.window()
        self.holds_w()
        said = run("script", self.desktop, "--seconds", "2", "print('RESULT', pixel((5, 5)))")
        self.assertEqual(said, "RESULT #000000")
        self.assertIn(self.W, self.down(), "it ended only after the other call")

    def test_a_script_without_input_leaves_the_key_of_another_down(self):
        self.window()
        watches = self.start("script", "sleep(3)")
        time.sleep(0.5)
        holds = self.start("script", "key_down('w')\nsleep(30)")
        until(lambda: self.W in self.down(), "w was down")
        self.assertIsNone(watches.poll(), "the first script was over before the second pressed the key")
        self.assertEqual(watches.wait(), 0)
        self.assertIn(self.W, self.down())
        holds.kill()
        until(lambda: self.W not in self.down(), "the stopped script released its key")

    def test_a_script_without_input_leaves_the_drag_of_another_call_alone(self):
        log = self.window()
        drag = self.start("drag", *"200 200 900 200 900 600 200 600".split())
        until(lambda: self.LEFT in self.down(), "the button was down")
        run("script", self.desktop, "print(pixel((5, 5)))")
        self.assertIsNone(drag.poll(), "the drag was over before the script")
        self.assertEqual(drag.wait(), 0)
        time.sleep(0.3)
        released = [e.split("root:(")[1].split(")")[0] for e in self.events(log, "ButtonRelease")]
        self.assertEqual(released, ["200,600"])

    def test_a_stopped_call_releases_a_button_that_was_down_when_it_began(self):
        log = self.window()
        first = self.start("drag", *"200 200 900 200 900 600".split())
        until(lambda: self.LEFT in self.down(), "the button was down")
        second = self.start("script", "sleep(4)\ndrag([(200, 200), (900, 600)], 30)")
        time.sleep(0.5)
        self.assertIsNone(first.poll(), "the first drag was over before the second call came")
        self.assertEqual(first.wait(), 0)
        self.assertEqual(self.down(), [], "the second drag began before the first call was over")
        until(lambda: self.LEFT in self.down(), "the button was down again")
        second.kill()
        until(lambda: self.down() == [], "the button was released", 3)
        self.assertEqual(len(self.events(log, "ButtonPress")), 2)

    def test_a_stopped_call_releases_all_that_it_pressed_and_nothing_else(self):
        self.window()
        self.start("script", "key_down('w')\nsleep(60)")
        until(lambda: self.W in self.down(), "w was down")
        drag = self.start("script", "key_down('ctrl')\ndrag([(200, 200), (900, 600)], 30)")
        until(lambda: self.LEFT in self.down(), "the button was down")
        self.assertCountEqual(self.down(), [self.W, self.CTRL, self.LEFT])
        drag.kill()
        until(lambda: self.down() == [self.W], "only w was still down", 3)

    def test_a_call_that_is_cancelled_while_it_waits_ends_at_once(self):
        log = self.window()
        self.holds_w()
        click = subprocess.Popen(["docker", "exec", "-i", f"deskbox-{self.desktop}", "inside", VERSION],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        click.stdin.write(b'{"tool": "click", "arguments": {"at": [300, 300]}}\n')
        click.stdin.flush()
        time.sleep(0.5)
        self.assertIsNone(click.poll(), "it did not wait for its turn")
        click.stdin.close()
        until(lambda: click.poll() is not None, "the cancelled call ended", 2)
        self.assertEqual(click.returncode, 1)
        self.assertIn(self.W, self.down())
        self.assertEqual(self.events(log, "ButtonPress"), [])

    def test_a_button_that_was_down_already_holds_up_no_other(self):
        log = self.window()
        self.inside(f"x11.motion(300, 300); x11.button({self.RIGHT}, 1)")
        for call in (("click", "300", "300"), ("scroll", "300", "300"), ("drag", "300", "300", "400", "400"),
                     ("script", "click((300, 300)); scroll((300, 300), 1); drag([(300, 300), (400, 400)])")):
            with self.subTest(call):
                started = time.monotonic()
                run(call[0], self.desktop, *call[1:])
                self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.down(), [self.RIGHT])
        time.sleep(0.3)
        pressed = [e.split("button ")[1].split(",")[0] for e in self.events(log, "ButtonPress")]
        self.assertEqual(pressed, ["3", "1", "5", "5", "5", "1", "1", "5", "1"])


class Stop(unittest.TestCase):
    """A person stops the agent while a call still sends input."""

    calls = {"type": {"text": "abcdefghij" * 60}, "key": {"keys": ["a"] * 200},
             "key held down": {"keys": ["a"], "hold_ms": 8000}, "scroll": {"at": [400, 400], "amount": 5000},
             "drag": {"points": [[200, 200], [900, 600]] * 8},
             "script": {"code": "key_down('w')\nwhile True:\n    click((300, 300))\n    sleep(0.05)"},
             "script that is stuck in one step": {"code": "key_down('w')\nsum(range(10 ** 12))"}}

    def lets_go(self, client: Client, desktop: str, log: str, stop) -> None:
        """Within a second after the stop, the app gets no more input, and nothing is down."""

        def events() -> dict[str, int]:
            seen = run("exec", desktop, "cat", log)
            return {kind: seen.count(f"\n{kind} event") for kind in
                    ("KeyPress", "KeyRelease", "ButtonPress", "ButtonRelease", "MotionNotify")}

        for name, arguments in self.calls.items():
            with self.subTest(name):
                run("click", desktop, "400", "400")
                before = events()
                client.start(name.split()[0], desktop=desktop, **arguments)
                while events() == before:
                    pass
                client = stop(client)
                time.sleep(1)
                after = events()
                time.sleep(1)
                self.assertEqual(events(), after, "input goes on")
                self.assertEqual(after["KeyPress"], after["KeyRelease"], "a key is still down")
                self.assertEqual(after["ButtonPress"], after["ButtonRelease"], "a button is still down")

    def launch(self, desktop: str) -> str:
        return run("launch", desktop, "xev", "-geometry", "900x600+100+100").split("App output: ")[1].split()[0]

    def client(self) -> Client:
        client = Client()
        self.addCleanup(client.close)
        return client

    def test_a_cancelled_call_sends_nothing_more(self):
        client = self.client()
        desktop = client.text("up")
        log = self.launch(desktop)

        def cancel(client: Client) -> Client:
            client.line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                    "params": {"requestId": client.id}}).encode())
            return client

        self.lets_go(client, desktop, log, cancel)
        client.text("type", desktop=desktop, text="z")
        self.assertIn("(keysym 0x7a, z)", run("exec", desktop, "tail", "-n", "30", log), "typing works afterwards")

    def test_input_works_when_the_file_that_counts_as_use_was_removed(self):
        client = self.client()
        desktop = client.text("up")  # one that does not end itself without the file
        run("exec", desktop, "rm", "/tmp/lease")
        self.assertEqual(client.text("key", desktop=desktop, keys=["b"]), "Pressed b")

    def test_nothing_goes_on_when_the_one_who_watches_over_it_fails(self):
        client = self.client()
        desktop = client.text("up")
        log = self.launch(desktop)
        run("click", desktop, "400", "400")

        def presses() -> int:
            return run("exec", desktop, "cat", log).count("KeyPress event")

        def shell(command: str) -> None:
            subprocess.run(["docker", "exec", f"deskbox-{desktop}", "sh", "-c", command], check=True)

        client.start("key", desktop=desktop, keys=["a"] * 900)
        while not presses():
            pass
        shell("rm /tmp/lease; mkdir /tmp/lease")
        self.assertTrue(client.reply()["result"]["isError"])
        shell("rmdir /tmp/lease")
        after = presses()
        time.sleep(1)
        self.assertEqual(presses(), after, "input goes on")

    def test_a_call_ends_with_the_process_that_made_it(self):
        desktop = run("up")
        self.addCleanup(run, "down", desktop)

        def kill(client: Client) -> Client:
            client.process.kill()
            return self.client()

        self.lets_go(self.client(), desktop, self.launch(desktop), kill)


class Screen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.desktop = run("up", "--mount", str(FIXTURES))
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{cls.desktop}"], capture_output=True)

    def app(self, *args: str) -> str:
        """Opens a window of the fixture app for one test and returns its id."""
        opened = run("launch", self.desktop, "python3", f"{FIXTURES}/gtk_app.py", *args)
        self.addCleanup(run, "exec", self.desktop, "sh", "-c", "pkill python3; pkill xmessage; sleep 0.3")
        return opened.split()[1]

    def test_a_large_app_is_read_completely(self):
        self.app("many", "4000")  # takes the driver over a second, where it stops by default from the second read on
        for _ in range(2):
            self.assertIn('"button 3999"', run("see", self.desktop, "--find", "button 3999"))

    def test_a_window_that_cannot_be_read_completely_says_so(self):
        self.app("many", "6000")
        self.assertIn("INCOMPLETE: part of this window has thousands", run("see", self.desktop))

    def test_an_app_that_does_not_answer_is_not_called_empty(self):
        self.app("fields")
        run("exec", self.desktop, "pkill", "-STOP", "python3")
        self.addCleanup(run, "exec", self.desktop, "pkill", "-CONT", "python3")
        self.assertIn("INCOMPLETE: the app did not answer in time", run("see", self.desktop))

    def test_controls_that_are_not_in_view_are_counted_and_can_be_listed(self):
        self.app("many", "50")
        text = run("see", self.desktop)
        self.assertRegex(text, r'"button 0"  @ \d+ \d+')
        self.assertNotIn('"button 49"', text)
        self.assertRegex(text, r"\(\d\d more not in view")
        self.assertIn('"button 49"  (not in view)', run("see", self.desktop, "--all"))

    def see_without(self, control: str, behind: str) -> str:
        """The screen when another window has opened in front of this one, which has the control."""
        front, text, deadline = behind, "", time.monotonic() + 15
        while (front == behind or control in text) and time.monotonic() < deadline:
            text = run("see", self.desktop)
            front = re.search(r"^(\d+) '", text, re.M)[1]
        self.assertNotEqual(front, behind)
        self.assertNotIn(control, text, "it is in the window behind")
        return text

    def test_a_window_without_a_tree_does_not_show_the_controls_behind_it(self):
        for name in ((), ("Main",)):
            with self.subTest(name):
                main = self.app("treeless", *name)
                self.assertIn("Controls of 'Open File'", self.see_without("push button", main))
                self.assertNotIn("Behind", run("see", self.desktop, "--find", "push button"))
                self.assertEqual(run("script", self.desktop, "print(controls('Behind'))"), "[]")
                run("focus", self.desktop, main)
                self.assertRegex(run("see", self.desktop), r'push button "Behind"  @ \d+ \d+')
                self.doCleanups()

    def test_the_front_one_of_two_windows_in_one_place_keeps_its_controls(self):
        text = self.see_without('push button "First"', self.app("twins"))
        run("click", self.desktop, *re.search(r'combo box "pick".* @ (\d+) (\d+)', text).groups())
        text = run("see", self.desktop, "--wait", "entry")
        self.assertIn('push button "Second"', text, "the open list has the keyboard, not the window")

    def test_untitled_dialog_shows_its_buttons(self):
        self.app("dialog")
        text = run("see", self.desktop)
        self.assertRegex(text, r'push button "Yes"  @ \d+ \d+')

    def test_open_menus_show_their_entries(self):
        self.app("menu")

        def point(text: str, label: str) -> tuple[str, ...]:
            places = re.findall(rf'"{label}".*  @ (\d+) (\d+)$', text, re.M)
            self.assertEqual(len(places), 1, f"{label!r} must be listed once with its point:\n{text}")
            return places[0]

        def opened(button: str) -> str:
            x, y = point(run("see", self.desktop), button)  # the menu opens to the right of the pointer
            run("click", self.desktop, str(int(x) - 20), y, "--button", "right")
            return run("see", self.desktop, "--wait-seconds", "1")

        text = opened("button 1")
        for label in ("Copy", "More", "Rename"):
            point(text, label)
        self.assertRegex(text, r'"button 2"  \(covered by a popup\)')
        point(text, "button 7")
        self.assertNotIn("Deep", text, "its submenu is closed")
        run("click", self.desktop, *point(run("see", self.desktop, "--find", "rename"), "Rename"))
        text = run("see", self.desktop, "--wait", "chose Rename")
        self.assertNotRegex(text, r'"Copy"|"Rename"|covered')
        point(text, "button 2")

        run("move", self.desktop, *point(opened("button 1"), "More"))
        run("click", self.desktop, *point(run("see", self.desktop, "--wait", "Deep"), "Deep"))
        run("see", self.desktop, "--wait", "chose Deep")

        run("click", self.desktop, *point(run("see", self.desktop), "Bar"))
        run("click", self.desktop, *point(run("see", self.desktop, "--wait", "Bar entry"), "Bar entry"))
        run("see", self.desktop, "--wait", "chose Bar entry")

    def test_the_context_menu_of_an_editable_combo_box_shows_its_entries(self):
        self.app("menu")
        x, y = map(int, re.search(r' text "one".*@ (\d+) (\d+)', run("see", self.desktop)).groups())
        run("click", self.desktop, str(x - 30), str(y - 8), "--button", "right")  # so that the menu covers the text
        text = run("see", self.desktop, "--wait-seconds", "1")
        self.assertRegex(text, r'"Select All"  @ \d+ \d+', "the menu must be listed")
        self.assertRegex(text, r' text "one".*\(covered by a popup\)')

    def test_values_of_fields(self):
        self.app("fields")
        text = run("see", self.desktop)
        self.assertIn('value="current text"', text)
        self.assertIn('value="blue"', text)

    def test_a_text_that_looks_like_rows_is_only_a_text(self):
        self.app("notes")
        text = run("see", self.desktop)
        self.assertEqual(re.findall(r'^ *push button "(.*?)"', text, re.M), ["Save"], f"only Save is a button:\n{text}")
        self.assertIn('- eggs - frame = "notes"', text)
        places = {label: [int(n) for n in re.search(rf'^ *{label}  @ (\d+) (\d+)$', text, re.M).groups()]
                  for label in ('label = "Street"', 'push button "Save"')}
        self.assertLess(places['label = "Street"'][1], places['push button "Save"'][1], text)
        run("click", self.desktop, *map(str, places['label = "Street"']))
        run("see", self.desktop, "--wait", "clicked Street")
        run("click", self.desktop, *map(str, places['push button "Save"']))
        run("see", self.desktop, "--wait", "clicked Save")

    def test_every_letter_of_a_text_arrives(self):
        """Also when more letters have no key than the keyboard has spare ones, and in the texts after that."""
        self.app("fields")
        run("click", self.desktop, *re.search(r'"current text".* @ (\d+) (\d+)', run("see", self.desktop)).groups())
        for text in ("Съешь же ещё этих мягких французских булок, да выпей чаю.", "Москва", "Rødgrød på Ærø, Åse!"):
            for how in (("type", text), ("script", f"type({text!r})")):
                with self.subTest(how[1]):
                    run("key", self.desktop, "ctrl+a", "Delete")
                    run(how[0], self.desktop, how[1])
                    self.assertIn(f'value="{text}"', run("see", self.desktop, "--wait", text[-6:]))

    def test_a_covered_or_minimised_window_offers_no_points_to_click(self):
        window = self.app("fields")
        x, y = run("see", self.desktop).splitlines()[1].rsplit(" at ", 1)[1].split(",")
        run("launch", self.desktop, "xmessage", "-geometry", f"400x300+{int(x) - 40}+{int(y) - 60}", "on top")
        text = run("see", self.desktop, "--window", window)
        self.assertIn('value="current text"  (covered by another window)', text)
        self.assertIn(f"run focus with {window}", text)
        run("focus", self.desktop, window)
        self.assertRegex(run("see", self.desktop), r'value="current text"  @ \d+ \d+')
        run("exec", self.desktop, "python3", "-c", "import ctypes; x = ctypes.CDLL('libX11.so.6'); "
            "x.XOpenDisplay.restype = ctypes.c_void_p; d = ctypes.c_void_p(x.XOpenDisplay(None)); "
            f"x.XIconifyWindow(d, ctypes.c_ulong({window}), 0); x.XFlush(d)")
        time.sleep(0.5)
        text = run("see", self.desktop, "--window", window)
        self.assertIn(f"minimised. Before you click in it, run focus with {window}", text)
        self.assertNotRegex(text, r"@ \d+ \d+")

    def test_a_wait_that_times_out_still_shows_the_screen(self):
        self.app("fields")
        with tempfile.TemporaryDirectory() as folder:
            text = run("see", self.desktop, "--wait", "nosuchtext", "--wait-seconds", "1", "--save", f"{folder}/s.png",
                       ok=False)
            self.assertIn("did not appear within 1 seconds", text)
            self.assertIn('value="current text"', text)
            self.assertEqual(Path(folder, "s.png").read_bytes()[16:24], b"\0\0\x05\0\0\0\x03\x20")  # 1280 x 800

    def test_a_wait_without_a_text_just_takes_that_long(self):
        self.app("counter", "5")  # stands still at first, and is done after 3.5 s
        self.assertIn('"value 0"', run("see", self.desktop))
        started = time.monotonic()
        text = run("see", self.desktop, "--wait-seconds", "5")
        self.assertGreater(time.monotonic() - started, 5)
        self.assertIn('"value 5"', text)

    def test_a_wait_of_no_seconds_looks_once(self):
        self.app("fields")
        started = time.monotonic()
        self.assertIn("did not appear within 0 seconds", run("see", self.desktop, "--wait", "nosuchtext",
                                                             "--wait-seconds", "0", ok=False))
        self.assertLess(time.monotonic() - started, 15)

    def test_an_empty_answer_says_why(self):
        self.app("fields")
        self.assertRegex(run("see", self.desktop, "--find", "nosuchtext"), r"none of its \d+ controls contains")
        opened = run("launch", self.desktop, "xmessage", "hello")
        self.assertIn("exposes no controls", run("see", self.desktop, "--window", opened.split()[1]))

    def test_a_recording_survives_a_bad_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            run("record", self.desktop)
            time.sleep(1)
            self.assertIn("existing folder", run("record", self.desktop, "--save", f"{folder}/no/v.mp4", ok=False))
            run("record", self.desktop, "--save", f"{folder}/v.mp4")
            self.assertIn(b"ftyp", Path(folder, "v.mp4").read_bytes()[:12])


class Isolation(unittest.TestCase):
    def test_container_settings_and_mounts(self):
        with tempfile.TemporaryDirectory() as folder:
            odd = Path(folder, 'a,readonly=false "b"')
            shared = Path(folder, "shared")
            odd.mkdir()
            shared.mkdir()
            desktop = run("up", "--mount", str(odd), "--mount", f"{shared}:rw")
            self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
            subprocess.run([str(CLI), "exec", desktop, "touch", f"{odd}/x"], capture_output=True)
            self.assertFalse(Path(odd, "x").exists(), "a mount without :rw must be read-only")
            run("exec", desktop, "touch", f"{shared}/x")
            self.assertTrue(Path(shared, "x").exists())
            container = json.loads(docker("inspect", f"deskbox-{desktop}"))[0]
            self.assertEqual(container["Args"][-2:], ["lease", "1800"], "the README says 30 minutes")
            host = container["HostConfig"]
            self.assertEqual((host["NetworkMode"], host["CapDrop"], host["SecurityOpt"], host["Privileged"]),
                             ("none", ["ALL"], ["no-new-privileges"], False))

    def test_viewer(self):
        desktop = run("up")
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
        viewing, arguments = subprocess.Popen([str(CLI), "view", desktop], stdout=subprocess.PIPE, text=True), ""
        while viewing.poll() is None:  # what other users of the host can see meanwhile
            arguments += subprocess.run(["ps", "axo", "args"], capture_output=True, text=True).stdout
        link = viewing.communicate()[0].strip()
        host, port = link.split("//")[1].split("/")[0].split(":")
        self.assertEqual(host, "127.0.0.1")
        self.assertTrue(link.endswith("&view_only=1"), "the page must not offer control")
        listening = [line.split()[1] for line in Path("/proc/net/tcp").read_text().splitlines()
                     if line.split()[1].endswith(f":{int(port):04X}") and line.split()[3] == "0A"]
        address = "".join(f"{byte:02X}" for byte in reversed(socket.inet_aton(host)))
        self.assertEqual(listening, [f"{address}:{int(port):04X}"], "the viewer listens on that address only")
        self.assertEqual(subprocess.run(["curl", "-sf", "-o", "/dev/null", link.split("#")[0]]).returncode, 0)
        self.assertEqual(run("exec", desktop, "x11vnc", "-query", "viewonly").splitlines()[-1], "ans=viewonly:1",
                         "the VNC server itself must refuse input")
        password = link.split("password=")[1].split("&")[0]
        self.assertFalse(password in arguments, "the viewer password must not be in process arguments")
        self.assertEqual(run("view", desktop), link, "a second call reuses the viewer")
        with mock.patch.dict(os.environ, DESKBOX_VIEW_ADDRESS=""):  # such as from a command that printed nothing
            self.assertEqual(run("view", desktop), link)
        with mock.patch.dict(os.environ, DESKBOX_VIEW_ADDRESS="::1"):
            other = run("view", desktop).split("#")[0]
        self.assertTrue(other.startswith("http://[::1]:"), other)
        self.assertEqual(subprocess.run(["curl", "-sf", "-o", "/dev/null", other]).returncode, 0)
        run("down", desktop)
        time.sleep(1)
        self.assertNotEqual(subprocess.run(["curl", "-s", "-o", "/dev/null", f"http://{host}:{port}/"]).returncode, 0)


    def test_a_viewer_with_control_controls(self):
        desktop = run("up")
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
        link = run("view", desktop, "--control")
        self.assertNotIn("view_only", link)
        self.assertEqual(subprocess.run(["curl", "-sf", "-o", "/dev/null", link.split("#")[0]]).returncode, 0)
        self.assertEqual(run("exec", desktop, "x11vnc", "-query", "viewonly").splitlines()[-1], "ans=viewonly:0")

    def test_the_home_folder_of_a_user_from_a_directory_is_refused(self):
        """Such a user, for example from LDAP, is not in /etc/passwd. getent finds them, and $HOME can be anything."""
        shared = tempfile.TemporaryDirectory()
        self.addCleanup(shared.cleanup)
        program = Path(shutil.copy(CLI, shared.name))
        program.chmod(0o755)  # that user is not the one who built it

        def mount(folder: str, *lines: str) -> str:
            code = ["mkdir -p /srv/people/me/app /tmp/bin", *lines, "chmod 755 /tmp/bin/*",
                    f"PATH=/tmp/bin:$PATH USER=me HOME=/tmp/elsewhere exec /deskbox up --mount {folder}"]
            return subprocess.run(
                ["docker", "run", "--rm", "--init", "--network", "none", "--user", "4321:4321", "--tmpfs",
                 "/srv:mode=1777", "--entrypoint", "sh", "--mount",
                 f"type=bind,source={program},target=/deskbox,readonly",
                 IMAGE, "-c", "\n".join(code)], capture_output=True, text=True).stderr

        known = """printf '#!/bin/sh\n[ "$*" = "passwd 4321" ] && echo me:x:4321:4321::/srv/people/me:/bin/sh\n' """ \
                ">/tmp/bin/getent"
        for folder in "/srv/people/me", "/srv/people", "/srv":
            self.assertIn("refused. It would expose", mount(folder, known))
        self.assertIn("docker is not installed", mount("/srv/people/me/app", known), "that one is taken")
        self.assertIn("refused", mount("/srv/people/me", "printf '#!/bin/sh\nexit 2\n' >/tmp/bin/getent"))


class LostViewer(unittest.TestCase):
    def test_a_viewer_whose_machine_vanished_is_let_go(self):
        """In a class of its own, because it takes the two minutes that such a viewer counts."""
        done = subprocess.run(
            ["docker", "run", "--rm", "--init", "--network", "none", "--cap-add", "NET_ADMIN",
             "--entrypoint", "python3", "--mount", f"type=bind,source={CLI},target=/deskbox,readonly",
             "--mount", f"type=bind,source={FIXTURES},target=/tests,readonly", IMAGE, "/tests/lost_viewer.py"],
            capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        for viewer, seconds in json.loads(done.stdout).items():
            self.assertTrue(110 < seconds < 130, f"the {viewer} viewer counted for {seconds} more seconds")


class Lifetime(unittest.TestCase):
    def test_the_program_needs_no_other_file(self):
        with tempfile.TemporaryDirectory() as folder:
            alone = shutil.copy(CLI, folder)
            desktop = subprocess.check_output([alone, "up"], text=True, cwd=folder).strip()
            self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
            link = subprocess.check_output([alone, "view", desktop], text=True, cwd=folder)
            self.assertEqual(subprocess.run(["curl", "-sf", "-o", "/dev/null", link.split("#")[0]]).returncode, 0)

    def test_a_viewer_opens_after_the_program_was_removed(self):
        """As by an update while an MCP client is connected."""
        with tempfile.TemporaryDirectory() as folder:
            client = Client(shutil.copy(CLI, folder))
            self.addCleanup(client.close)
            client.text("up")
        link = client.text("view")
        self.assertEqual(subprocess.run(["curl", "-sf", "-o", "/dev/null", link.split("#")[0]]).returncode, 0)

    def own_image(self, *lines: str) -> str:
        """An image that a user built from the one of this version."""
        name = f"deskbox-test:{os.urandom(4).hex()}"
        recipe = "\n".join([f"FROM {IMAGE}", *lines])
        subprocess.run(["docker", "build", "-q", "-t", name, "-"], input=recipe.encode(), check=True,
                       capture_output=True)
        self.addCleanup(subprocess.run, ["docker", "rmi", name], capture_output=True)
        return name

    def test_an_image_of_another_version_is_refused(self):
        for label, version in (("0.0.1", "0.0.1"), ('""', "before 0.2.1")):
            image = self.own_image(f"LABEL deskbox.version={label}")
            self.assertIn(f"was built from deskbox {version}, and this is {VERSION}. Build it again FROM",
                          run("up", "--image", image, ok=False))

    def test_a_desktop_of_another_version_gets_no_input(self):
        """As one that was running while deskbox was updated."""
        calls = (("click", "300", "300"), ("move", "310", "310"), ("scroll", "300", "300"), ("type", "a"), ("key", "a"),
                 ("drag", "200", "200", "400", "400"), ("drag", "200", "200", "400", "400", "300", "200"),
                 ("script", "key('a')"))
        for name, lines in (("0.0.1", ["ENV DESKBOX_VERSION=0.0.1", "LABEL deskbox.version=0.0.1"]),
                            ("before 0.2.1", ['LABEL deskbox.version=""', "RUN rm /usr/local/bin/inside"])):
            desktop = leased(self.own_image(*lines), 120)
            self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{desktop}"], capture_output=True)
            within = ["docker", "exec", f"deskbox-{desktop}", "sh", "-c"]
            subprocess.run([*within, "xev >/tmp/xev 2>&1 & until grep -q Expose /tmp/xev; do sleep 0.1; done"],
                           check=True, stdout=subprocess.DEVNULL)
            for tool, *arguments in calls:
                with self.subTest(f"{tool} in {name}"):
                    self.assertIn(f"Desktop {desktop} runs deskbox {name}, and this is {VERSION}. Start a new",
                                  run(tool, desktop, *arguments, ok=False))
            seen = subprocess.check_output([*within, "cat /tmp/xev"], text=True)
            self.assertNotRegex(seen, "KeyPress|ButtonPress|MotionNotify")

    def test_an_image_built_from_this_version_works(self):
        desktop = run("up", "--image", self.own_image("RUN touch /extra"))
        self.addCleanup(run, "down", desktop)
        self.assertIn("Sent left click", run("click", desktop, "5", "5"))

    def test_starts_for_any_host_user(self):
        output = subprocess.run(
            ["docker", "run", "--rm", "--init", "--network", "none", "--cap-drop", "ALL", "--user", "1234:1234",
             IMAGE, "lease", "0"], capture_output=True, text=True)
        self.assertEqual(output.returncode, 0, output.stderr)

    def test_who_keeps_a_desktop_alive(self):
        # Each is in use as soon as it has started, because starting the others can take longer than its lease.
        abandoned = leased(IMAGE, 8)
        recorded = leased(IMAGE, 8)
        run("record", recorded)
        watched = leased(IMAGE, 8)
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{watched}"], capture_output=True)
        run("view", watched)
        docker("exec", "-d", f"deskbox-{watched}", "sh", "-c", "sleep 60 | socat - TCP:127.0.0.1:5900")
        executing = leased(IMAGE, 8)
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", f"deskbox-{executing}"], capture_output=True)
        worker = threading.Thread(target=run, args=("exec", executing, "sleep", "18"))
        worker.start()
        time.sleep(16)
        self.assertEqual([exists(d) for d in (abandoned, recorded, watched, executing)], [False, False, True, True],
                         "abandoned, recorded, watched, executing")
        worker.join()

    def test_killing_the_mcp_owner_in_the_middle_of_a_call_removes_its_desktops(self):
        client = Client()
        self.addCleanup(client.close)
        first, second = client.text("up"), client.text("up")
        client.text("view", desktop=second)
        client.start("exec", desktop=first, command=["sleep", "600"])
        time.sleep(0.5)
        os.kill(client.process.pid, signal.SIGKILL)
        self.assertTrue(gone_within(first, 5) and gone_within(second, 5))


    def test_killing_the_client_removes_its_desktops(self):
        """It is the client that is killed here, and deskbox has to notice."""
        code = """if True:
            import json, subprocess, sys
            server = subprocess.Popen([sys.argv[1], "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            for tool, arguments in ("up", {}), ("exec", {"command": ["sleep", "600"]}):
                server.stdin.write(json.dumps({"id": tool, "method": "tools/call", "params": {
                    "name": tool, "arguments": arguments}}).encode() + b"\\n")
                server.stdin.flush()
                print(json.loads(server.stdout.readline())["result"]["content"][0]["text"], flush=True)"""
        client = subprocess.Popen([sys.executable, "-c", code, CLI], stdout=subprocess.PIPE, text=True)
        self.addCleanup(client.communicate)
        desktop = client.stdout.readline().strip()
        while "sleep 600" not in run("exec", desktop, "ps", "ax"):
            pass
        client.kill()
        self.assertTrue(gone_within(desktop, 5))


class Mcp(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.addCleanup(self.client.close)

    def test_every_tool_and_requests_sent_ahead(self):
        client = self.client
        client.send("initialize", protocolVersion="2025-06-18")
        self.assertEqual(client.reply()["result"]["serverInfo"]["name"], "deskbox")
        client.send("tools/list")
        tools = {tool["name"]: tool for tool in client.reply()["result"]["tools"]}
        self.assertEqual([name for name, tool in tools.items() if tool["annotations"]["readOnlyHint"]], ["list"])
        desktop = client.text("up")
        with tempfile.TemporaryDirectory() as folder:
            calls = {
                "launch": {"command": ["xev"]}, "see": {"still": True}, "click": {"at": [5, 5]}, "type": {"text": "a"},
                "key": {"keys": ["b"]}, "scroll": {"at": [5, 5]}, "move": {"at": [5, 5]},
                "drag": {"points": [[5, 5], [50, 5]]}, "exec": {"command": ["id"]},
                "record": {}, "view": {}, "script": {"code": "print(1)"}}
            sent = [client.start(name, desktop=desktop, **arguments) for name, arguments in calls.items()]
            for name, number in zip(calls, sent):  # all were sent before the first reply was read
                reply = client.reply()
                self.assertEqual(reply["id"], number)
                self.assertNotIn("isError", reply["result"], f"{name}: {reply}")
                if name == "see":
                    self.assertTrue(base64.b64decode(reply["result"]["content"][1]["data"]).startswith(b"\x89PNG"))
                    window = int(re.search(r"^(\d+) '", reply["result"]["content"][0]["text"], re.M)[1])
            client.text("focus", desktop=desktop, window=window)
            client.text("record", desktop=desktop, save=f"{folder}/v.mp4")
        self.assertIn(desktop, client.text("list"))
        client.text("down", desktop=desktop)
        self.assertEqual(set(tools), {*calls, "up", "focus", "list", "down"})

    def test_the_changes_that_see_shows_add_up_to_the_screen(self):
        """A client that pastes each picture where the text says must have the real screen after every see."""
        client, screens, parts = self.client, {}, []

        def pixels(png):  # deskbox writes PNG files without filters
            width, height = struct.unpack(">II", png[16:24])
            data = zlib.decompress(png[41:-16])
            return width, height, [data[y * (width * 3 + 1) + 1:(y + 1) * (width * 3 + 1)] for y in range(height)]

        def see(desktop, **arguments):
            with tempfile.TemporaryDirectory() as folder:
                words, *pictures = client.call("see", desktop=desktop, save=f"{folder}/s.png", **arguments)["content"]
                real = pixels(Path(folder, "s.png").read_bytes())
            places = re.findall(r"(\d+),(\d+) to (\d+),(\d+) \(add", words["text"]) or [(0, 0, 1280, 800)]
            for picture, place in zip(pictures, places, strict=bool(pictures)):
                width, height, lines = pixels(base64.b64decode(picture["data"]))
                left, top, right, bottom = map(int, place)
                self.assertEqual((width, height), (right - left, bottom - top))
                screen = screens.setdefault(desktop, [b""] * 800)
                for y, line in enumerate(lines, top):
                    screen[y] = screen[y][:left * 3] + line + screen[y][right * 3:]
            self.assertEqual(screens[desktop], real[2])
            parts.append("Only what changed" in words["text"])
            return words["text"]

        one, two = client.text("up", mount=[str(FIXTURES)]), client.text("up")
        app = ["python3", f"{FIXTURES}/gtk_app.py"]
        client.text("launch", desktop=two, command=["xmessage", "second desktop"])
        client.text("launch", desktop=one, command=[*app, "busy"])  # a spinner that never stops
        client.text("launch", desktop=one, command=[*app, "fields"])  # a text caret that blinks
        for desktop in (one, two, one):
            see(desktop)
        self.assertIn("looks exactly as in your last see", see(two))
        client.text("type", desktop=one, text="typed over the caret")
        see(one)
        window = re.search(r"(\d+) 'fields' (\d+)x\d+ at (\d+),(\d+)", see(one))
        x, y = int(window[3]) + int(window[2]) // 2, int(window[4]) - 8  # its title bar
        client.text("drag", desktop=one, points=[[x, y], [x + 150, y + 200]])
        see(one)
        client.text("key", desktop=one, keys=["alt+F4"])
        self.assertNotIn("'fields'", see(one))
        see(two)
        self.assertGreaterEqual(sum(parts), 3)  # else this has only compared whole screens
        client.text("click", desktop=two, at=[5, 5])
        slow = client.start("see", desktop=two, wait="never", wait_seconds=2)
        client.line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                "params": {"requestId": slow}}).encode())
        self.assertNotIn("your last see", see(two))  # the client never got the one before
        for desktop in (one, two):
            client.text("down", desktop=desktop)

    def test_cancelled_calls_leave_one_picture_in_the_desktop(self):
        client = self.client
        desktop = client.text("up")
        for _ in range(3):
            client.text("see", desktop=desktop)
            slow = client.start("see", desktop=desktop, wait="never", wait_seconds=20)
            client.line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                    "params": {"requestId": slow}}).encode())
        self.assertEqual(len(client.call("see", desktop=desktop)["content"]), 2, "the whole screen")
        kept = run("exec", desktop, "sh", "-c", "ls /dev/shm | grep -c seen")
        self.assertEqual(kept, "1")

    def test_the_only_desktop_needs_no_id(self):
        client = self.client
        self.assertIn("You have no desktop", client.call("see")["content"][0]["text"])
        first = client.text("up")
        self.assertEqual(client.text("exec", command=["echo", "here"]), "here")
        self.assertIn("Sent left click", client.text("click", at=[5, 5]))
        client.text("down")
        self.assertIn("You have no desktop", client.call("see")["content"][0]["text"])
        self.assertFalse(exists(first))

    def test_of_several_desktops_one_must_be_named(self):
        client = self.client
        first, second = client.text("up"), client.text("up")
        reply = client.call("exec", command=["echo", "here"])
        self.assertTrue(reply["isError"])
        self.assertRegex(reply["content"][0]["text"], f"You have 2 desktops: {first}, {second}. Say which")
        self.assertEqual(client.text("exec", desktop=second, command=["echo", "here"]), "here")

    def test_a_script_shows_what_changed_since_the_last_look(self):
        client = self.client
        desktop = client.text("up", mount=[str(FIXTURES)])
        client.text("launch", desktop=desktop, command=["python3", f"{FIXTURES}/gtk_app.py", "many", "3"])
        self.assertEqual(len(client.call("see", desktop=desktop)["content"]), 2)
        code = "move(controls('button 1')[0])\nsleep(1)\nprint('over the button')"  # its color fades in
        words, *pictures = client.call("script", desktop=desktop, code=code)["content"]
        self.assertRegex(words["text"], r"^over the button\nOnly what changed since your last see, 1 picture: ")
        self.assertEqual(len(pictures), 1)
        self.assertIn("No screenshot", client.text("see", desktop=desktop))
        code = "move((5, 5))\nsleep(1)\nassert False"
        words, *pictures = client.call("script", desktop=desktop, code=code)["content"]
        self.assertRegex(words["text"], r"^Stopped at line 3(?s:.*)\nOnly what changed since your last see, 1 pic")
        self.assertEqual(len(pictures), 1)
        client.text("down", desktop=desktop)

    def test_no_line_or_call_ends_the_server(self):
        client = self.client
        desktop = client.text("up")
        client.line(b"")
        for line in (b"{not json", b"[]", b'"text"', b"\xff\xfe", b'{"id": 1, "method": "tools/call", "params": "x"}'):
            client.line(line)
            self.assertIn("error", client.reply(), line)
        for tool, arguments in (
                ("up", {"mount": ["~nosuchuser/x"]}), ("exec", {"desktop": desktop, "command": ["echo", "a\0b"]}),
                ("exec", {"desktop": desktop, "command": ["echo", "\ud800"]}), ("nosuchtool", {})):
            self.assertTrue(client.call(tool, **arguments)["isError"], tool)
        self.assertEqual(client.text("exec", desktop=desktop, command=["echo", "alive"]), "alive")

    def test_arguments_of_the_wrong_type_are_refused(self):
        client = self.client
        for tool, arguments in (("key", {"keys": "Return"}), ("click", {"at": "5,5"}), ("click", {"at": [5, True]}),
                                ("click", {"at": [5]}), ("drag", {"points": [5, 5, 9, 9]}),
                                ("click", {"button": "up"}), ("click", {"colour": "red"})):
            rest = {"at": [5, 5]} if tool == "click" else {}
            result = client.call(tool, desktop="none", **{**rest, **arguments})
            self.assertTrue(result.get("isError"))
            self.assertRegex(result["content"][0]["text"], "must be|Unknown argument", arguments)

    def test_a_stuck_call_blocks_nobody_else_and_can_be_ended(self):
        client = self.client
        stuck, other = client.text("up"), client.text("up")
        first = client.start("exec", desktop=stuck, command=["sh", "-c", "sleep 600; true"])
        self.assertEqual(client.text("exec", desktop=other, command=["echo", "free"]), "free")
        client.line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                "params": {"requestId": first}}).encode())
        # The next reply is for this call: a cancelled one gets none, and its process is gone.
        left = client.text("exec", desktop=stuck, command=["sh", "-c", "pgrep -x sleep || echo none"])
        self.assertEqual(left, "none")
        second = client.start("exec", desktop=stuck, command=["xev"])
        time.sleep(0.5)
        down = client.start("down", desktop=stuck)
        replies = {reply["id"]: reply["result"] for reply in (client.reply(), client.reply())}
        self.assertEqual(replies[down]["content"][0]["text"], f"Removed {stuck}")
        self.assertTrue(replies[second]["isError"])


if __name__ == "__main__":
    unittest.main()
