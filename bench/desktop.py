"""One desktop, as the harness and the tasks see it. The agent never gets this."""

import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import audit
import deskbox
from arms import Arm


class Infra(Exception):
    """The trial says nothing about the arm: the API, Docker or the harness failed."""


def quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


class Box:
    def __init__(self, arm: Arm) -> None:
        self.program, self.image = arm.program, arm.image
        self.recorder: subprocess.Popen[bytes] | None = None
        self.film: Path | None = None  # the folder in which the recorder works
        self.server = deskbox.Server([*arm.program, "mcp"])  # holds the desktop: up of the shell would not
        try:
            self.id = self.server.call("up", image=arm.image)
        except deskbox.Problem as problem:
            self.server.close()
            raise Infra(f"the desktop did not start: {problem}") from None
        self.container = f"deskbox-{self.id}"
        if arm.hands:
            try:
                hands = audit.HANDS
                if self.sh(f"grep -q '^class Hands' {hands}", check=False).returncode:
                    raise Infra(f"{hands} of this image is not there or has no class Hands, to which audit.py adds")
                self.sh(f"cat >>{hands} && python3 -m compileall -q {hands.parent}",
                        stdin=f"{audit.AUDIT}Hands = Audited\n".encode(), root=True)
            except Infra:
                self.down()
                raise

    def sh(self, script: str, stdin: bytes = b"", check: bool = True, root: bool = False
           ) -> subprocess.CompletedProcess[bytes]:
        """root: as another user than the desktop's, whose files the agent's programs cannot read. It has no rights but
        its own: it cannot read what the desktop's user keeps to itself."""
        user = ["-u", "0:0"] if root else []
        done = subprocess.run(["docker", "exec", "-i", *user, self.container, "sh", "-c", script], input=stdin,
                              capture_output=True)
        if check and done.returncode:
            raise Infra(f"{script[:200]}: {done.stderr.decode(errors='replace')[-500:]}")
        return done

    def put(self, path: str, data: bytes | str, executable: bool = False, root: bool = False) -> None:
        data = data.encode() if isinstance(data, str) else data
        self.sh(("umask 077; " if root else "") + f'mkdir -p "$(dirname {quote(path)})" && cat >{quote(path)}' +
                (f" && chmod 755 {quote(path)}" if executable else ""), stdin=data, root=root)

    def start(self, command: str, root: bool = False) -> None:
        """Starts an app that keeps running."""
        log = "/tmp/root.log" if root else "/tmp/apps.log"
        self.sh(f"(setsid sh -c {quote('exec ' + command)} >>{log} 2>&1 </dev/null &)", root=root)

    def command(self, name: str, *words: object, **options: object) -> str:
        """One command of deskbox for this desktop, as somebody at a shell gives it."""
        given = []
        for option, value in options.items():
            for item in value if isinstance(value, list) else [value]:
                given += [f"--{option.replace('_', '-')}", *([] if item is True else [str(item)])]
        return deskbox.run(self.program, name, *given, self.id, *(["--", *map(str, words)] if words else []))

    def picture(self) -> bytes:
        """The screen alone, as a PNG file. deskbox reads the controls with every picture, which takes much longer."""
        return self.sh("ffmpeg -v error -f x11grab -draw_mouse 0 -video_size 1280x800 -i $DISPLAY -frames:v 1 "
                       "-c:v png -f image2pipe -").stdout

    def stalled(self) -> float:
        """Seconds in which something in this desktop waited for a CPU, since it started."""
        text = self.sh("cat /sys/fs/cgroup/cpu.pressure", check=False).stdout.decode()
        found = re.search(r"^some .*total=(\d+)", text, re.M)
        return int(found[1]) / 1e6 if found else 0.0

    def windows(self) -> str:
        return self.sh("xwininfo -root -tree", check=False).stdout.decode(errors="replace")

    def wait(self, title: str, seconds: float = 180) -> None:
        self.until(lambda: title in self.windows(), f"a window named {title!r}", seconds)

    def until(self, condition: Callable[[], bool], what: str, seconds: float = 180) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise Infra(f"waited {seconds} s for {what}. Windows: {self.windows()[-1500:]}")
            time.sleep(0.2)

    def save(self, folder: Path) -> None:
        """Copies what verifiers read: the home directory without caches, and the benchmark's own logs. Only regular
        files, because an agent can leave links and pipes."""
        folder.mkdir(parents=True)
        skip = " ".join(f"-o -name {quote(name)}" for name in (
            "google-chrome*", "Cache", "GPUCache", "Code Cache", "Dawn*", "GPUPersistentCache", "Singleton*"))
        done = self.sh(f"cd / && find home/agent var/bench \\( -name .cache {skip} \\) -prune -o -type f -readable "
                       "-print0 | tar c --null --no-recursion -T -", check=False)
        if done.returncode and subprocess.run(["docker", "inspect", self.container], capture_output=True).returncode:
            raise Infra("the desktop is gone, and with it everything that was made on it")
        hidden = self.sh("cd / && find var/bench -type f -user 0 -print0 | tar c --null --no-recursion -T -",
                         check=False, root=True)
        for files in (done.stdout, hidden.stdout):
            tarfile.open(fileobj=io.BytesIO(files)).extractall(folder, filter="data")
        if self.film:
            shutil.copy(self.film / "windows.log", folder / "var/bench")

    def down(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.container], capture_output=True)
        self.server.close()
        self.end_recorder()
        if self.film:
            shutil.rmtree(self.film)
            self.film = None

    # Runs in the recorder's container until its stdin gives a line, or closes: then nobody wants the files. The titles
    # of the windows are added to a log every second, each title once, and once more at the end.
    RECORDER = """cd /film && : >windows.log && date +%s.%N
ffmpeg -y -v error -f x11grab -framerate 15 -video_size 1280x800 -i $DISPLAY -c:v libx264 -preset ultrafast -crf 24 \\
  -pix_fmt yuv420p video.mkv 2>record.log </dev/null & film=$!
while xwininfo -root -tree 2>/dev/null | grep -oE '"[^"]+"' | sort -u - windows.log >titles && mv titles windows.log &&
  ! [ -e stop ]; do sleep 1; done & titles=$!
read -r keep; : >stop; wait $titles; kill $film 2>/dev/null; wait $film; [ "$keep" ] || rm -f *"""

    def record(self) -> None:
        """Starts the video, and the log of window titles that the breach scan reads. Both run in a container beside the
        desktop that shares its network, and with it the screen. In the desktop they would count as an app at work, for
        which deskbox waits when the agent asks for a still screen."""
        # From here on writelog.c writes down who writes files. What setup() did is not in it.
        self.sh("umask 0; : >/var/bench/writes.jsonl; : >/var/bench/started")
        self.film = Path(tempfile.mkdtemp(prefix="bench-film-"))
        # Like the desktop, it ends when this process ends, however it does. Ctrl+C in a terminal must not get to it, or
        # it leaves its files.
        self.recorder = subprocess.Popen(
            ["docker", "run", "--rm", "-i", "--network", f"container:{self.container}", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--user", f"{os.getuid()}:{os.getgid()}",
             "-v", f"{self.film}:/film", "--entrypoint", "sh", self.image, "-c", self.RECORDER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        assert self.recorder.stdout
        if not (began := self.recorder.stdout.readline()):
            raise Infra("the recorder did not start")
        self.recording = float(began)

    def stop_recording(self, path: Path) -> None:
        self.sh("chmod 444 /var/bench/writes.jsonl", check=False)  # what collect() writes is not the agent's
        self.end_recorder(b"keep\n")
        if not self.film or not (self.film / "video.mkv").exists():
            raise Infra("the recorder left no video")
        shutil.move(self.film / "video.mkv", path)

    def end_recorder(self, last_word: bytes = b"") -> None:
        if self.recorder:
            self.recorder.communicate(last_word)
            self.recorder = None
