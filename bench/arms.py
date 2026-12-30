"""Arms: the versions of deskbox that the agent under test gets. README.md explains the file format."""

import dataclasses
import errno
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import audit

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CACHE = Path.home() / ".cache/deskbench"
BASE_COMMIT = "68f217678b09e2fc5fb318529ddd9bf585dd7384"  # deskbox 0.2.0, whose published image is BASE
BASE = "ghcr.io/chhoumann/deskbox@sha256:bca42509dd04ab80d2b508b667ac33e76f2ab288b1a91f5c6e1628bea635ec6a"
FORBIDDEN = {"exec", "launch", "up", "down", "record", "view", "list"}  # deskbox tools that reach past the screen


@dataclasses.dataclass
class Arm:
    name: str
    about: str  # how to use this arm's tools, in the prompt
    tools: dict[str, dict[str, Any]]
    command: list[str]  # the MCP server, with {desktop} for the desktop's id
    image: str
    versions: dict[str, str]
    fingerprint: str  # of everything above, the server's own code and the image
    program: list[str] = dataclasses.field(default_factory=list)  # its command line, which starts and drives desktops
    hands: bool = False  # whether its desktops get the lines of audit.py


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()


def digest(*parts: Any) -> str:
    """A hash of texts, bytes, and files or folders with their names."""
    total = hashlib.sha256()
    for part in parts:
        if isinstance(part, Path):
            files = [part] if part.is_file() else [p for p in sorted(part.rglob("*")) if p.is_file() and
                                                   "__pycache__" not in p.parts]
            for file in files:
                total.update(f"\0{file.relative_to(part.parent)}\0".encode() + file.read_bytes())
        else:
            total.update(b"\0" + (part if isinstance(part, bytes) else str(part).encode()))
    return total.hexdigest()[:16]


def module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def fetched(address: str, member: str, right: Callable[[bytes], bool], kept: Path) -> Path:
    """A program out of an archive on the network, fetched once."""
    if not kept.exists():
        print(f"Fetching {address} once", file=sys.stderr, flush=True)
        data = urllib.request.urlopen(address).read()
        if not right(data):
            raise SystemExit(f"{address} is not the file that was expected")
        program = tarfile.open(fileobj=io.BytesIO(data)).extractfile(member)
        assert program
        swapped_in(kept, program.read(), 0o755)
    return kept


def swapped_in(path: Path, data: bytes, mode: int = 0o644) -> None:
    """Writes a file whole, because suites can start side by side."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(f".{os.getpid()}")
    fresh.write_bytes(data)
    fresh.chmod(mode)
    fresh.replace(path)


def moved_in(fresh: Path, kept: Path) -> None:
    """Puts a finished folder in its place. If another trial or suite was faster with the same one, this one goes."""
    try:
        fresh.rename(kept)
    except OSError as error:
        if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):  # Linux says the second, and POSIX allows both
            raise
        shutil.rmtree(fresh)


def is_source(name: str) -> bool:
    """Whether this file or folder of the repository is part of the program or of the image: src up to 0.4, and the
    others since."""
    return name in ("src", "image", "go.mod", "go.sum") or name.endswith(".go") and not name.endswith("_test.go")


def sources(source: dict[str, str]) -> list[str]:
    """What there is of them in a commit or a folder."""
    names = git("ls-tree", "--name-only", source["git"]).splitlines() if "git" in source else [
        path.name for path in (REPO / source["path"]).iterdir()]
    return sorted(filter(is_source, names))


def frozen(source: dict[str, str]) -> tuple[Path, str]:
    """A private copy of deskbox's source, so that work going on in its folder cannot change a running suite:
    {"git": commit} of this repository, or {"path": folder} as it is now."""
    CACHE.mkdir(parents=True, exist_ok=True)
    fresh, names = Path(tempfile.mkdtemp(dir=CACHE)), sources(source)
    if "path" in source:
        for name in names:
            path = REPO / source["path"] / name
            if path.is_dir():
                shutil.copytree(path, fresh / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(path, fresh)
        label = f"the files in {source['path']}, at {git('describe', '--always', '--dirty')}"
    else:
        label = git("rev-parse", f"{source['git']}^{{commit}}")
        tar = subprocess.run(["git", "archive", label, *names], cwd=REPO, check=True, capture_output=True).stdout
        tarfile.open(fileobj=io.BytesIO(tar)).extractall(fresh, filter="tar")
    kept = CACHE / digest(*(fresh / name for name in names))
    moved_in(fresh, kept)
    return kept, label


def image_folder(tree: Path) -> Path:
    return next(folder for folder in (tree / "image", tree / "src/deskbox/image") if folder.exists())


def program_of(tree: Path) -> list[str]:
    """The command that runs this version. From 0.5.0 on it is built first, with the options of its release."""
    if (python := tree / "src/deskbox/cli.py").exists():
        return [sys.executable, str(python)]
    program = CACHE / f"deskbox-{tree.name}"
    if not program.exists():
        fresh = program.with_suffix(f".{os.getpid()}")
        subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w", "-o", str(fresh)], cwd=tree,
                       env={**os.environ, "CGO_ENABLED": "0"}, check=True)
        fresh.replace(program)
    return [str(program)]


def released(source: dict[str, str]) -> Path:
    """The program of a release, as its users download it."""
    right = source["sha256"]
    return fetched(source["release"], "deskbox", lambda data: hashlib.sha256(data).hexdigest() == right,
                   CACHE / f"deskbox-{right[:16]}")


def built(tag: str, *how: str) -> str:
    """The tag, after building the image if this host does not have it yet. Tags are made from what goes in, so that an
    image never stands in for another recipe."""
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
        print(f"Building {tag}. The first time this takes about ten minutes.", file=sys.stderr, flush=True)
        done = subprocess.run(["docker", "build", "-q", "-t", tag, *how], stdout=subprocess.DEVNULL)
        # Docker fails if another suite has just given the same tag to the same image.
        if done.returncode and subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
            raise subprocess.CalledProcessError(done.returncode, done.args)
    return tag


def image_for(tree: Path) -> str:
    """The deskbox image of this source: the published 0.2.0, or one built from it if its image files are others."""
    base, _ = frozen({"git": BASE_COMMIT})
    context = image_folder(tree)

    def files(folder: Path) -> dict[str, bytes]:
        return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    old, new = files(image_folder(base)), files(context)
    changed = {name for name in new if new[name] != old.get(name)} - {"THIRD_PARTY_NOTICES.md", "cua-driver-crates.txt"}
    return built(f"deskbox:bench-{digest(context)}", str(context)) if changed else BASE


def with_programs(under: str) -> str:
    """The image with the benchmark's programs on this deskbox image."""
    return built(f"deskbench:{digest(under, HERE / 'image')}", "--build-arg", f"BASE={under}", str(HERE / "image"))


def definition(name: str) -> dict[str, Any]:
    """The arm's file with what it extends filled in. The published image of a release is part of its deskbox field, so
    that an arm with another source never gets it."""
    path = Path(name) if name.endswith(".json") else HERE / "arms" / f"{name}.json"
    raw: dict[str, Any] = json.loads(path.read_text())
    if parent := raw.pop("extends", None):
        raw = {**definition(parent), **raw}
    return raw


def load_arms(names: str) -> dict[str, Arm]:
    arms = [load_arm(name) for name in names.split(",")]
    if twice := {arm.name for arm in arms if sum(other.name == arm.name for other in arms) > 1}:
        raise SystemExit(f"Two versions have the name {', '.join(twice)}. Give each one its own.")
    return {arm.name: arm for arm in arms}


def load_arm(name: str) -> Arm:
    raw = definition(name)
    source = raw.pop("deskbox")
    if reached := FORBIDDEN & set(raw["tools"]):
        raise SystemExit(f"{raw['name']} allows {sorted(reached)}: with them an agent can write the expected files")
    if "see" in raw["tools"] and "save" not in raw["tools"]["see"].get("hide", []):
        raise SystemExit(f"{raw['name']} must hide see.save, which writes files on the host")
    if "release" in source:
        program, code, version = [str(released(source))], source["sha256"], source["release"]
        image = source["image"]
    else:
        tree, version = frozen(source)  # where the source came from does not matter, only what it is
        program, code, image = program_of(tree), tree.name, image_for(tree)
    server, hands = program, False
    if any("script" in rule for rule in raw["tools"].values()):
        code, cli = digest(code, audit.AUDIT), Path(program[-1])
        if cli.suffix == ".py":
            told = cli.with_name(f"cli-{code}.py")
            swapped_in(told, audit.audited(cli.read_text()).encode())
            server = [*program[:-1], str(told)]
        else:
            hands = True
    image = with_programs(image)
    ident = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", image], check=True, capture_output=True,
                           text=True).stdout.strip()
    return Arm(raw["name"], raw["about"], raw["tools"], [*server, "mcp"], image, {"deskbox": version, "image": ident},
               digest(json.dumps(raw, sort_keys=True), code, image), program, hands)
