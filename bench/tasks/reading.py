"""Reads files that an agent made. They are untrusted, so the programs that open them run in a container of their own:
no network, no rights, a read-only copy of the file, and nothing of the trial's desktop."""

import functools
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import Any

from arms import CACHE, HERE, load_arm, moved_in
from desktop import Infra

# Blender's renderer and GIMP need a display. Xvfb writes its number once it accepts clients.
DISPLAYED = "read -r n < <(Xvfb -screen 0 1280x800x24 -nolisten tcp -displayfd 1 2>/dev/null) && export DISPLAY=:$n\n"


PREPARING = threading.Lock()  # of the readers' image, which the first trial builds that asks for it


@functools.cache
def reader() -> tuple[str, bytes]:
    """The image of the arm deskbox-020, for every arm alike, and its id."""
    try:
        arm = load_arm("deskbox-020")
        return arm.image, arm.versions["image"].encode()
    except (OSError, subprocess.CalledProcessError) as error:
        raise Infra(f"Docker does not answer: {error}") from None


SECONDS = 900  # a right scene with a finely divided tower took more than 300 on a busy host


def contained(script: str, files: dict[str, bytes], seconds: int = SECONDS) -> dict[str, bytes]:
    """Runs a shell script in a new container. It finds the files in /in and returns what it writes to /out. The same
    question about the same files is answered from the cache, because one end state is judged many times. A reader that runs
    out of time or memory, and a failure of Docker, are Infra: they say nothing about the files."""
    with PREPARING:
        image, ident = reader()
    total = hashlib.sha256(ident + script.encode())
    for name, data in sorted(files.items()):
        total.update(f"\0{name}\0{len(data)}\0".encode() + data)
    kept = CACHE / "read" / total.hexdigest()[:32]
    if not kept.exists():
        kept.parent.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(dir=kept.parent))
        try:
            (work / "in").mkdir()
            (work / "out").mkdir()
            for name, data in files.items():
                (work / "in" / name).write_bytes(data)
            done = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--init",
                    "--network",
                    "none",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges",
                    "--memory",
                    "4g",
                    "--memory-swap",
                    "4g",
                    "--cpus",
                    "4",
                    "--pids-limit",
                    "512",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "-e",
                    "HOME=/tmp",
                    "-v",
                    f"{work}/in:/in:ro",
                    "-v",
                    f"{work}/out:/out",
                    "--entrypoint",
                    "bash",
                    image,
                    "-c",
                    f'timeout {seconds} bash -c "$0"',
                    DISPLAYED + script,
                ],
                capture_output=True,
                text=True,
                errors="replace",
            )
            if done.returncode in (124, 125, 137):  # timeout's own code, Docker's own code, and killed
                raise Infra(f"reading was stopped ({done.returncode}): {(done.stdout + done.stderr)[-1000:]}")
            if done.returncode:
                raise RuntimeError(f"reading failed ({done.returncode}): {(done.stdout + done.stderr)[-1500:]}")
            moved_in(work / "out", kept)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return {p.name: p.read_bytes() for p in kept.iterdir() if p.is_file() and not p.is_symlink()}


VERIFIER = """
import importlib, json, sys
from pathlib import Path
sys.path[:0] = ["/tmp/bench", "/tmp/bench/tasks"]
checks, error = [], ""
def check(name, ok, detail=""):
    checks.append([name, bool(ok), str(detail)])
    return bool(ok)
try:
    importlib.import_module(sys.argv[1]).verify(json.load(open("/in/params.json")), Path("/tmp/end"), check)
except Exception as problem:
    error = f"{type(problem).__name__}: {problem}"
json.dump([checks, error], open("/out/checks.json", "w"))
"""


def packed(folder: Path, files: list[Path]) -> bytes:
    """The same archive for the same files, whenever it is made."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for file in sorted(files):
            info = tarfile.TarInfo(str(file.relative_to(folder)))
            info.size = file.stat().st_size
            with file.open("rb") as data:
                tar.addfile(info, data)
    return out.getvalue()


def verified(task: Any, params: dict[str, Any], end: Path, check: Any) -> None:
    """Runs the verifier of a task that opens the agent's files itself."""
    files = {
        "code.tar": packed(HERE, [*HERE.glob("*.py"), *(HERE / "tasks").glob("*.py")]),
        "end.tar": packed(end, [p for p in end.rglob("*") if p.is_file()]),
        "params.json": json.dumps(params).encode(),
        "verifier.py": VERIFIER.encode(),
    }
    script = "mkdir /tmp/bench /tmp/end && tar xf /in/code.tar -C /tmp/bench && tar xf /in/end.tar -C /tmp/end && "
    made = contained(f"{script}python3 -I /in/verifier.py {task.__name__}", files)
    checks, error = as_json(made, "checks.json")
    for one in checks:
        check(*one)
    if error:
        raise RuntimeError(error)


def picture(data: bytes) -> bytes:
    """A PNG of a picture that an agent made, at most 1600 pixels wide."""
    made = contained("ffmpeg -v error -i /in/a -vf \"scale='min(1600,iw)':-1\" /out/a.png", {"a": data})
    if "a.png" not in made:
        raise RuntimeError("no picture came out of it")
    return made["a.png"]


def pixels(images: dict[str, bytes], width: int, height: int) -> dict[str, bytes]:
    """Pictures as RGB, scaled to one size with every pixel counted, for comparing two of them."""
    script = "".join(
        f"ffmpeg -v error -i /in/{n} -frames:v 1 -vf scale={width}:{height}:flags=area,format=rgb24 "
        f"-f rawvideo /out/{n} </dev/null\n"
        for n in images
    )
    return contained("set -e\n" + script, images)


def difference(a: bytes, b: bytes, width: int, height: int) -> float:
    """The mean difference of two pictures, from 0 to 255."""
    got = pixels({"a": a, "b": b}, width, height)
    return sum(abs(x - y) for x, y in zip(got["a"], got["b"])) / max(1, len(got["a"]))


def image_size(data: bytes) -> tuple[int, int, str]:
    out = contained(
        "ffprobe -v error -select_streams v:0 -show_entries stream=width,height,codec_name -of json /in/a >/out/a.json",
        {"a": data},
    )
    stream = json.loads(out["a.json"])["streams"][0]
    return stream["width"], stream["height"], stream["codec_name"]


def as_json(files: dict[str, bytes], name: str) -> Any:
    return json.loads(files[name])
