"""Tools with which people watch the screen, later or live."""
import contextlib
import os
import secrets
import signal
import subprocess
import time
from pathlib import Path

from answer import Answer, Problem
from still import RECORDER
from x11 import HEIGHT, WIDTH

VIDEO, VIDEO_LOG = Path("/tmp/record.mp4"), Path("/tmp/record.log")


def in_background(log: Path, *command: str, folder: str | None = None) -> int:
    """Starts a program that stays when this one ends, and returns its process id."""
    with log.open("wb") as output:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, cwd=folder,
                                start_new_session=True).pid


def recording() -> bool:
    if RECORDER.exists():
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(RECORDER.read_text()), 0)
            return True
    return False


def record(save: bool = False, saved: bool = False) -> str | Answer:
    """Starts a recording, or with save ends it and returns the video. That stays until the host says that it is saved,
    so that a failed write can be repeated."""
    if saved:
        for file in (RECORDER, VIDEO, VIDEO_LOG):
            file.unlink()
        return ""
    if not save:
        if recording():
            raise Problem("Already recording. Stop it with save first.")
        RECORDER.write_text(str(in_background(
            VIDEO_LOG, "ffmpeg", "-y", "-v", "error", "-f", "x11grab", "-framerate", "15", "-video_size",
            f"{WIDTH}x{HEIGHT}", "-i", os.environ["DISPLAY"], "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt",
            "yuv420p", "-movflags", "+faststart", str(VIDEO))))
        return "Recording"
    if not RECORDER.exists():
        raise Problem("Not recording.")
    if recording():
        os.kill(int(RECORDER.read_text()), signal.SIGINT)
        while recording():
            time.sleep(0.05)
    video = VIDEO.read_bytes() if VIDEO.exists() else b""
    if not video:
        raise Problem(VIDEO_LOG.read_text(errors="replace").strip() or "The recorder wrote nothing.")
    return Answer("", file=video)


def listens(port: int) -> bool:
    return f":{port:04X} " in Path("/proc/net/tcp").read_text()


def view(control: bool = False, port: int = 0) -> Answer:
    """Starts the viewer unless it runs already. port is the one on the host that leads to it, which the next call gets
    back."""
    vnc, web = (5901, 6081) if control else (5900, 6080)
    password, bridge = Path(f"/tmp/viewer-{vnc}.password"), Path(f"/tmp/viewer-{vnc}.port")
    if not password.exists():
        password.write_text(secrets.token_hex(4))
        in_background(Path(f"/tmp/viewer-{vnc}.log"), "x11vnc", "-display", os.environ["DISPLAY"], "-localhost",
                      "-rfbport", str(vnc), "-forever", "-shared", *([] if control else ["-viewonly"]), "-passwdfile",
                      str(password), "-quiet")
        in_background(Path(f"/tmp/viewer-{vnc}.web.log"), "python3", "-m", "websockify", "--web", "/opt/novnc",
                      f"127.0.0.1:{web}", f"127.0.0.1:{vnc}", folder="/opt/websockify")
        while not (listens(web) and listens(vnc)):
            time.sleep(0.05)
    if port:
        bridge.write_text(str(port))
    return Answer("", viewer={"password": password.read_text(), "web": web,
                              "port": int(bridge.read_text()) if bridge.exists() else 0})
