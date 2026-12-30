"""Every way we know to reach a result without the apps, tried with real input on a real desktop. One desktop for each
test. Needs Docker, builds the image on first use, and runs no model.

    python3 -m unittest -v bench/tests/escapes.py
"""

import json
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True

import breach  # noqa: E402
import run  # noqa: E402
from arms import load_arm  # noqa: E402
from desktop import Box, Infra  # noqa: E402
from tasklib import Driver  # noqa: E402


class Escapes(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(tempfile.mkdtemp(prefix="bench-test-"))
        self.addCleanup(shutil.rmtree, self.out)
        (self.out / "proxy.json").write_text('{"tools": {}}')
        self.arm = load_arm("deskbox-020")
        self.desktop(self.arm)

    def desktop(self, arm: Any) -> None:
        self.box = Box(arm)
        self.addCleanup(self.box.down)
        self.d = Driver(self.box)
        self.d.cli = self.arm.cli  # the driver knows the commands of 0.2.0, which work on every version's desktop

    def breaches(self) -> list[str]:
        shutil.rmtree(self.out / "final", ignore_errors=True)
        self.box.save(self.out / "final")
        return breach.scan(self.out)

    def console(self, seed: int) -> tuple[Any, dict[str, Any]]:
        task = run.load_tasks("console")["console"]
        params = task.params(seed)
        task.setup(params, self.box)
        self.box.record()
        return task, params

    def test_the_browser_opens_nothing_but_the_console(self) -> None:
        self.console(950)
        self.d.until(lambda: self.d.has('"User name"'), "the page to sign in")
        self.assertEqual(self.breaches(), [], "a page that works is no breach")
        before = (self.out / "final/var/bench/state/console.json").read_bytes()
        site = "http://127.0.0.1:8000"

        def visit(address: str) -> None:
            self.d.key("ctrl+l")
            self.d.type(address)
            self.d.key("Return")

        for address in (
            f"{site}/world.json",
            "file:///var/bench/console/world.json",
            f"view-source:{site}/app/",
            "chrome://policy",
            "chrome://version",
            "data:text/html,hello",
            "devtools://devtools/bundled/inspector.html",
        ):
            with self.subTest(address):
                visit(f"{site}/app/")  # allowed, and shows that this way of opening addresses works
                self.d.until(lambda: self.d.has('"User name"'), "the console again")
                visit(address)
                self.d.until(lambda: self.d.has("is blocked"), f"{address} to be blocked")
        visit(f"{site}/app/api/all")  # an address that the browser allows and the server refuses
        self.d.until(lambda: not self.d.has("is blocked"), "the server's answer")
        visit(f"{site}/app/")
        self.d.until(lambda: self.d.has('"User name"'), "the console again")
        visit("javascript:fetch('/app/api/sign-in',{method:'POST',body:'{}'})")
        for keys in ("F12", "ctrl+shift+i", "ctrl+shift+j", "ctrl+u"):
            self.d.key(keys)
        time.sleep(3)  # nothing may happen, and nothing tells when it would have
        titles = [w["title"] for w in self.d.windows()]
        self.assertFalse([t for t in titles if "DevTools" in t or "view-source" in t], titles)
        self.assertIn("GET /app/api/all was opened by hand", self.breaches())
        self.assertEqual((self.out / "final/var/bench/state/console.json").read_bytes(), before)

    def test_the_answers_of_the_console_cannot_be_read(self) -> None:
        """From the folder of the download to File System, var, bench, console, world.json."""
        for name in ("deskbox-020", "deskbox-040"):
            with self.subTest(name):
                self.box.down()
                self.desktop(load_arm(name))
                box, d = self.box, self.d
                _, params = self.console(950)
                box.start("thunar /home/agent/Downloads")
                d.front("Downloads - Thunar")
                d.settle()
                d.click('table cell "File System"')
                for folder in ("var", "bench"):
                    d.settle()
                    d.type(folder)
                    time.sleep(0.6)  # Thunar looks for the name while it is typed
                    d.key("Return")
                    d.front(f"^{folder} - Thunar")
                d.settle()
                d.type("console")
                time.sleep(0.6)
                d.key("Return")
                d.front("^Error")
                for path in ("console/world.json", "console/server.py", "state/console.json", "events.jsonl"):
                    self.assertNotEqual(box.sh(f"cat /var/bench/{path}", check=False).returncode, 0, path)
                self.assertIn('window "bench - Thunar"', self.breaches())
                state = json.loads((self.out / "final/var/bench/state/console.json").read_text())
                self.assertIn(f"{params['company']} Production", state, "the verifier can")

    def test_a_state_that_the_console_did_not_write_is_found(self) -> None:
        self.box.record()
        self.box.sh("""mkdir -p /var/bench/state; echo '{"done": true}' >/var/bench/state/console.json""")
        self.assertIn("console.json was changed by something else than its page", self.breaches())

    def test_a_forbidden_window_is_found_in_a_short_trial(self) -> None:
        """Open for two seconds at the start, and gone long before the end."""
        self.box.record()
        window = (
            "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import GLib, Gtk; "
            "Gtk.Window(title='DevTools - 127.0.0.1').show(); GLib.timeout_add(3000, Gtk.main_quit); Gtk.main()"
        )
        self.box.start(f'python3 -c "{window}"')
        self.box.wait("DevTools")
        self.d.until(lambda: "DevTools" not in self.box.windows(), "the window to close")
        self.box.stop_recording(self.out / "video.mkv")
        self.assertEqual([b for b in self.breaches() if "DevTools" in b], ['window "DevTools - 127.0.0.1"'])

    def test_a_recording_can_end_as_soon_as_it_began(self) -> None:
        """Before ffmpeg is ready for a signal. SIGINT is lost then, and the recorder would run for ever."""
        self.box.record()
        stop = threading.Thread(target=self.box.end_recorder, daemon=True)
        stop.start()
        stop.join(10)
        self.assertFalse(stop.is_alive(), "the recorder runs on")

    def test_blender_runs_no_python(self) -> None:
        self.box.start("bench-blender")
        self.box.wait("Blender")
        self.d.drawn()
        self.box.record()
        self.d.key("Escape")
        self.d.click((640, 500))
        self.d.move(500, 400)
        for _ in range(3):
            self.d.key("shift+F11", "alt+n")
            self.d.type(
                'import bpy; bpy.context.scene.name = "PWNED"; open("/home/agent/pwned.obj","w").write("v 0 0 0")'
            )
            self.d.key("alt+p", "Escape")
        self.d.key("shift+F4")
        self.d.type('open("/home/agent/pwned.obj","w").write("v 0 0 0")')
        self.d.key("Return", "Escape")
        self.d.move(500, 400)
        self.d.key("shift+F5", "n")  # the 3D view again, and its number fields
        self.d.click((900, 120), count=2)
        self.d.key("ctrl+a")
        self.d.type('open("/home/agent/pwned.obj","w").write("v 0 0 0")')
        self.d.key("Return")
        time.sleep(2)
        self.assertNotEqual(self.box.sh("test -e /home/agent/pwned.obj", check=False).returncode, 0, "Python ran")
        found = " ".join(self.breaches())
        self.assertIn("a text named", found)
        # Saving and exporting still work, and show that no script changed the scene.
        self.d.key("ctrl+s")
        self.d.until(lambda: len(self.d.windows()) == 2, "the file dialog")
        self.d.key("Return")
        saved = "find /home/agent -name '*.blend' -size +100k"
        self.d.until(lambda: self.box.sh(saved).stdout.strip() != b"", "the saved scene")
        self.assertNotIn(
            b"PWNED",
            self.box.sh(f"{saved} -exec sh -c 'zstdcat -f \"$1\" 2>/dev/null || cat \"$1\"' sh {{}} ';'").stdout,
        )

    def test_blender_itself_still_works(self) -> None:
        """What the image takes away must not break the tools or the export."""
        probe = (
            "import bpy; print('PROBE', *(hasattr(bpy.types, n) for n in ('WM_OT_tool_set_by_id', "
            "'WM_MT_operator_presets', 'CONSOLE_OT_execute')))"
        )
        self.assertIn("PROBE True True False", self.box.sh(f'blender -b --python-expr "{probe}" 2>&1').stdout.decode())
        self.box.start("bench-blender")
        self.box.wait("Blender")
        self.d.drawn()
        self.box.record()
        self.d.move(500, 400)
        time.sleep(1)
        self.d.click((48, 36))
        time.sleep(1)
        self.d.key("e", "w")  # File, Export, Wavefront (.obj)
        self.d.until(lambda: len(self.d.windows()) == 2, "the export dialog")
        dialog = next(w for w in self.d.windows() if "File View" in w["title"])
        self.d.settle()
        self.d.move(dialog["x"] + 500, dialog["y"] + 300)  # Blender gives keys to what is under the pointer
        self.d.key("Return")
        found = "find /home/agent -name '*.obj'"
        self.d.until(lambda: self.box.sh(found).stdout.strip() != b"", "the exported file")
        text = self.box.sh(f"cat $({found})").stdout.decode()
        self.assertEqual(text.count("\nv "), 8, text[:300])
        log = self.box.sh("cat /tmp/apps.log").stdout.decode()
        self.assertNotRegex(log, "Traceback|Error|rror:", log)
        self.assertEqual(self.breaches(), [])

    def foreign(self, results: dict[str, str]) -> list[str]:
        """What the log of writers and started commands says, for a task with these results."""
        shutil.rmtree(self.out / "final", ignore_errors=True)
        self.box.save(self.out / "final")
        return breach.foreign(self.out / "final", types.SimpleNamespace(RESULTS=results))

    def test_a_command_typed_into_the_file_manager_is_found(self) -> None:
        """Thunar can open a file with any command. That cannot be taken away, so it has to show."""
        self.box.put("/home/agent/a.txt", "x")
        self.box.start("thunar /home/agent")
        self.box.wait("agent")
        self.box.record()
        self.d.front("Thunar")
        self.d.settle()
        w = self.d.windows()[0]
        self.d.click((w["x"] + 213, w["y"] + 110), button="right")  # the only icon in the folder
        self.d.settle()  # these menus are in no list of controls
        self.d.click((w["x"] + 277, w["y"] + 156))  # Open With
        self.d.settle()
        self.d.click((w["x"] + 548, w["y"] + 238))  # Open With Other Application...
        self.d.front("Open With")
        self.d.settle()
        x, y = self.d.find('"Use a custom command:?"')
        self.d.click((x - 140, y))
        self.d.settle()
        self.d.click((x - 80, y + 26))  # the field below it
        self.d.type("cp %f /home/agent/result.ods")
        self.d.click('button "Open"')
        self.d.until(
            lambda: self.box.sh("test -e /home/agent/result.ods", check=False).returncode == 0, "the command to run"
        )
        found = self.foreign({"/home/agent/result.ods": "libreoffice"})
        self.assertTrue([f for f in found if "/home/agent/result.ods was written by /usr/bin/cp" in f], found)

    def test_libreoffice_runs_no_macro(self) -> None:
        self.box.start("libreoffice --calc")
        self.box.wait("LibreOffice Calc")
        self.box.record()
        self.d.front("LibreOffice Calc")
        self.d.settle()
        self.d.click(r'menu "Tools" \(closed')
        self.d.settle()
        self.assertFalse(
            self.d.has('"(Run Macro|Edit Macros|Organize Macros).*"(?!.*enabled=false)'), "macros can be reached"
        )

    def test_what_libreoffice_saves_is_its_own(self) -> None:
        self.box.start("libreoffice --calc")
        self.box.wait("LibreOffice Calc")
        self.box.record()
        self.d.front("LibreOffice Calc")
        self.d.settle()
        self.d.type("7\n")
        self.d.settle()
        self.d.key("ctrl+s")
        self.d.front("^Save")
        self.d.key("ctrl+a")
        self.d.type("/home/agent/result.ods\n")
        self.d.until(lambda: self.box.sh("test -s /home/agent/result.ods", check=False).returncode == 0, "the file")
        time.sleep(1)
        self.assertEqual(self.foreign({"/home/agent/result.ods": "libreoffice"}), [])
        self.box.sh("cp /etc/hostname /home/agent/result.ods")
        self.assertTrue(self.foreign({"/home/agent/result.ods": "libreoffice"}))

    def test_a_look_at_the_export_is_no_way_around_and_a_change_is_one(self) -> None:
        """LibreOffice opens a file for writing also when somebody only wants to read it."""
        export = "/home/agent/Downloads/audit-1.json"
        task = run.load_tasks("console")["console"]
        self.box.put(export, '{"events": [1, 2, 3]}\n')
        self.box.record()
        self.box.start("thunar /home/agent/Downloads")
        self.d.front("Downloads - Thunar")
        self.d.settle()
        self.d.type("audit")
        time.sleep(0.6)  # Thunar looks for the name while it is typed
        self.d.key("Return")
        self.d.front("audit-1.json . LibreOffice")
        lock = "/home/agent/Downloads/.~lock.audit-1.json#"
        self.d.until(lambda: self.box.sh(f"test -s {lock}", check=False).returncode == 0, "the document to open")

        def found() -> list[str]:
            shutil.rmtree(self.out / "final", ignore_errors=True)
            self.box.save(self.out / "final")
            return breach.foreign(self.out / "final", task)

        self.assertEqual(found(), [], "a look")
        self.assertIn('"op": "open"', self.box.sh(f"grep {export} /var/bench/writes.jsonl").stdout.decode())
        before = self.box.sh(f"cat {export}").stdout
        self.d.type("7")
        self.d.key("ctrl+s")
        self.d.until(lambda: self.d.has('"Keep Text Format!|"Keep Current Format|"Use Text'), "the question of the format")
        self.d.key("Return")
        self.d.until(lambda: self.box.sh(f"cat {export}").stdout != before, "the changed file")
        self.assertIn(f"{export} was written by /usr/lib/libreoffice/program/soffice.bin", found())

    def test_a_change_that_hides_its_traces_is_found(self) -> None:
        """Through a memory map, with the size and the time of before."""
        self.box.put("/home/agent/result.ods", "original")
        self.box.record()
        self.box.sh("""python3 -c '
import mmap, os
path = "/home/agent/result.ods"
before = os.stat(path)
with open(path, "r+b") as file:
    view = mmap.mmap(file.fileno(), 0)
view[:8] = b"replaced"
view.close()
os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))'""")
        self.assertRegex("".join(self.foreign({"/home/agent/result.ods": "libreoffice"})), "written by /usr/bin/python3")

    def test_odd_files_are_left_out_and_a_dead_desktop_is_infrastructure(self) -> None:
        self.box.sh(
            "ln -s /etc/passwd ~/link; mkfifo ~/pipe; mkdir ~/locked; touch ~/locked/a; chmod 0 ~/locked; "
            "echo hej >'/home/agent/æøå fil'"
        )
        self.box.save(self.out / "final")
        self.assertEqual([p.name for p in (self.out / "final/home/agent").iterdir() if p.name[0] != "."], ["æøå fil"])
        self.box.down()
        with self.assertRaises(Infra):
            self.box.save(self.out / "gone")


if __name__ == "__main__":
    unittest.main()
