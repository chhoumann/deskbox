#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "pillow"]
# ///
"""The desktop tasks in one command: runs the trials, asks the judge by eye, makes the videos and writes the scorecard.

  suite.py --arms deskbox-040 --tasks console --seeds 41 --out DIR      a small try: one version, one task, one seed
  suite.py --arms deskbox-020,deskbox-040 --out DIR                     two versions side by side, all six tasks

An arm is the name of a file in bench/arms, or the path of one. The same command again goes on where it stopped.
"""

import argparse
import importlib.util
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a changed file in a folder of tasks would be a changed task

import eye  # noqa: E402
import report  # noqa: E402
import run  # noqa: E402
import video  # noqa: E402
from agent import claude, claude_env  # noqa: E402
from arms import BASE_COMMIT, REPO, definition, load_arms, sources  # noqa: E402


def missing(arms: str) -> list[str]:
    """What this computer lacks, one line for each, looked up before anything is built or paid for."""
    def fails(*command: str) -> bool:
        return subprocess.run(command, cwd=REPO, capture_output=True).returncode != 0

    lacks = []
    if platform.machine() != "x86_64" or sys.version_info < (3, 12):
        lacks.append(f"This needs x86_64 and Python 3.12, not {platform.machine()} and {platform.python_version()}.")
    lacks += [f"The Python package {name} is not installed." for name, module in (("numpy", "numpy"), ("pillow", "PIL"))
              if not importlib.util.find_spec(module)]
    gone = [name for name in ("git", "docker", "ffmpeg", "ffprobe", "setpriv") if not shutil.which(name)]
    lacks += [f"The program {name} is not installed." for name in gone]
    if "docker" not in gone:
        if fails("docker", "version"):
            lacks.append("Docker does not answer. Is it running, and may this user call it?")
        elif fails("docker", "buildx", "version"):
            lacks.append("Docker's buildx is not installed. It builds the images.")
    versions = {"deskbox 0.2.0": {"git": BASE_COMMIT}}
    for name in arms.split(","):
        try:
            versions[name] = definition(name)["deskbox"]
        except (OSError, ValueError, KeyError) as error:
            lacks.append(f"There is no version {name}: {error}")
    for name, source in versions.items() if "git" not in gone else []:
        if set(source) not in ({"git"}, {"path"}, {"release", "sha256", "image"}):
            lacks.append(f"deskbox of {name} has {', '.join(source)}. "
                         "It takes git, or path, or release, sha256 and image.")
        elif "path" in source and not (REPO / source["path"]).is_dir():
            lacks.append(f"The folder of {name} does not exist: {REPO / source['path']}")
        elif "git" in source and fails("git", "cat-file", "-e", f"{source['git']}^{{commit}}"):
            lacks.append(f"The commit of {name} is not in this clone. A shallow clone lacks it: "
                         "git fetch --unshallow --tags")
        elif "release" not in source and "go.mod" in sources(source) and not shutil.which("go"):
            lacks.append(f"The program go is not installed. It builds {name}.")
    # Without the user's settings, like the runs: a key or a key helper in them signs no run in.
    signed_in = [claude(), "--setting-sources", "", "auth", "status"]
    if not lacks and subprocess.run(signed_in, env=claude_env(), capture_output=True).returncode:
        lacks.append("Claude Code is not signed in. Start claude once and sign in, or set ANTHROPIC_API_KEY. "
                     "A key in your own settings of Claude Code does not count, because the runs do not read them.")
    return lacks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms", required=True, help="one or two versions of deskbox, separated by a comma")
    parser.add_argument("--out", required=True, type=Path, help="folder for trials, videos and the scorecard")
    parser.add_argument("--tasks", default="all", help="such as office,gimp")
    parser.add_argument("--seeds", default="41-42", type=run.seeds_of,
                        help="such as 1-3 or 1,5. A seed makes the names, numbers and places of a task")
    parser.add_argument("--desktops", type=int, default=2, help="how many may be open at once, 4 GB of memory each")
    args = parser.parse_args()
    if len(args.arms.split(",")) > 2:
        parser.error("the scorecard compares two versions at most")
    run.end_at_a_signal()
    if lacks := missing(args.arms):
        sys.exit("\n".join(lacks))
    out = args.out.expanduser().resolve()
    tasks, arms = run.load_tasks(args.tasks), load_arms(args.arms)
    run.sweep(arms, tasks, args.seeds, args.desktops, out)
    cells = [run.cell(out, arm, name, tasks[name], seed)
             for name in tasks for arm in arms.values() for seed in args.seeds]
    trials = [trial for where in cells if (trial := run.finished(where))]
    report.scorecard(cells, out)  # already now, because what follows takes a while and only adds to it
    if run.stopping.is_set():
        sys.exit(75)  # not finished, try again later
    skipped = eye.judge_all(trials, tasks) + video.make_all(trials, tasks)
    report.scorecard(cells, out, skipped)
    print("\n".join([*skipped, str(out / "scorecard.md")]))


if __name__ == "__main__":
    main()
