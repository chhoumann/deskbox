"""One desktop, as the harness and the tasks see it. The agent never gets this."""

import io
import re
import subprocess
import tarfile
import time
from collections.abc import Callable
from pathlib import Path

from arms import Arm


class Infra(Exception):
    """The trial says nothing about the arm: the API, Docker or the harness failed."""


def quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


class Box:
    def __init__(self, arm: Arm) -> None:
        self.cli = arm.cli
        try:
            self.id = self.cli.up(image=arm.image)
        except self.cli.Problem as problem:
            raise Infra(f"the desktop did not start: {problem}") from None
        self.container = f"deskbox-{self.id}"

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

    def down(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.container], capture_output=True)
        if child := self.cli.mcp_owned.pop(self.id, None):
            child.wait()

    # A command that adds the titles of the windows that are open now to a log, each title once.
    TITLES = ("cd /var/bench && touch windows.log && { xwininfo -root -tree 2>/dev/null | grep -oE '\"[^\"]+\"' | "
              "cat windows.log - | sort -u >windows.log.$$; mv windows.log.$$ windows.log; }")

    def record(self) -> None:
        """Starts the video, and the log of window titles that the breach scan reads."""
        # From here on writelog.c writes down who writes files. What setup() did is not in it.
        self.sh("umask 0; : >/var/bench/writes.jsonl; : >/var/bench/started")
        self.recording = time.time()
        # Each look is written before the next one. A pipe that runs all the time would keep titles in its buffers.
        self.sh(f"(setsid sh -c {quote(f'while {self.TITLES}; do sleep 1; done')} >/dev/null 2>&1 </dev/null &)")
        self.sh("(setsid ffmpeg -y -v error -f x11grab -framerate 15 -video_size 1280x800 -i $DISPLAY -c:v libx264 "
                "-preset ultrafast -crf 24 -pix_fmt yuv420p /tmp/trial.mkv >/tmp/record.log 2>&1 </dev/null & "
                "echo $! >/tmp/trial.pid)")

    def stop_recording(self, path: Path) -> None:
        self.sh(self.TITLES, check=False)
        self.sh("chmod 444 /var/bench/writes.jsonl", check=False)  # what collect() writes is not the agent's
        path.write_bytes(self.sh("kill -INT $(cat /tmp/trial.pid); while kill -0 $(cat /tmp/trial.pid) 2>/dev/null; "
                                 "do sleep 0.05; done; cat /tmp/trial.mkv", check=False).stdout)
