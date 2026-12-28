"""Arms: the versions of deskbox that the agent under test gets. README.md explains the file format."""

import dataclasses
import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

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
    cli: Any = None  # the deskbox module that starts this arm's desktops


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


def frozen(source: dict[str, str]) -> tuple[Path, str]:
    """A private copy of deskbox's source, so that work going on in its folder cannot change a running suite:
    {"git": commit} of this repository, or {"path": folder} as it is now."""
    CACHE.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(dir=CACHE))
    if "path" in source:
        folder = REPO / source["path"]
        shutil.copytree(folder / "src", fresh / "src", ignore=shutil.ignore_patterns("__pycache__"))
        label = f"the files in {source['path']}, at {git('describe', '--always', '--dirty')}"
    else:
        label = git("rev-parse", f"{source['git']}^{{commit}}")
        tar = subprocess.run(["git", "archive", label, "src"], cwd=REPO, check=True, capture_output=True).stdout
        tarfile.open(fileobj=io.BytesIO(tar)).extractall(fresh, filter="tar")
    kept = CACHE / digest(fresh / "src")
    if kept.exists():
        shutil.rmtree(fresh)
    else:
        fresh.rename(kept)
    return kept, label


def built(tag: str, *how: str) -> str:
    """The tag, after building the image if this host does not have it yet. Tags are made from what goes in, so that an
    image never stands in for another recipe."""
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
        print(f"Building {tag}. The first time this takes about ten minutes.", file=sys.stderr, flush=True)
        subprocess.run(["docker", "build", "-q", "-t", tag, *how], check=True, stdout=subprocess.DEVNULL)
    return tag


def image_for(tree: Path) -> str:
    """The image with the benchmark's programs on this deskbox version: on the published 0.2.0, or, for a version with
    other image files, on an image built from those."""
    base, _ = frozen({"git": BASE_COMMIT})

    def files(root: Path) -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in sorted((root / "src/deskbox/image").iterdir()) if p.is_file()}

    old, new = files(base), files(tree)
    changed = {name for name in new if new[name] != old.get(name)} - {"THIRD_PARTY_NOTICES.md", "cua-driver-crates.txt"}
    context = tree / "src/deskbox/image"
    under = built(f"deskbox:bench-{digest(context)}", str(context)) if changed else BASE
    return built(f"deskbench:{digest(under, HERE / 'image')}", "--build-arg", f"BASE={under}", str(HERE / "image"))


def definition(name: str) -> dict[str, Any]:
    """The arm's file with what it extends filled in."""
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
    tree, version = frozen(raw.pop("deskbox"))  # where the source came from does not matter, only what it is
    cli = module(tree / "src/deskbox/cli.py", f"deskbox_{re.sub(r'[^a-z0-9]', '_', raw['name'])}")
    cli.server_mode = True  # its desktops are then held by this process
    if reached := FORBIDDEN & set(raw["tools"]):
        raise SystemExit(f"{raw['name']} allows {sorted(reached)}: with them an agent can write the expected files")
    if "see" in raw["tools"] and "save" not in raw["tools"]["see"].get("hide", []):
        raise SystemExit(f"{raw['name']} must hide see.save, which writes files on the host")
    server = [sys.executable, str(tree / "src/deskbox/cli.py")]
    if any("script" in rule for rule in raw["tools"].values()):
        wrapper = HERE / "arms/script-server.py"
        server, code = [sys.executable, str(wrapper), server[1], "{desktop}"], digest(tree.name, wrapper)
    else:
        server, code = [*server, "mcp"], tree.name
    image = image_for(tree)
    ident = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", image], check=True, capture_output=True,
                           text=True).stdout.strip()
    return Arm(raw["name"], raw["about"], raw["tools"], server, image, {"deskbox": version, "image": ident},
               digest(json.dumps(raw, sort_keys=True), code, image), cli)
