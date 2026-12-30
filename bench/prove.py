#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "pillow"]
# ///
"""Proves that tasks can be done and that their verifiers are right, without a model: the untouched start state fails, a
scripted driver that uses only mouse and keyboard passes, and each plausible wrong end state fails.

  prove.py --tasks console --seeds 1 --out DIR
"""

import argparse
import concurrent.futures
import json
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

import breach  # noqa: E402
import grade  # noqa: E402
import run  # noqa: E402
from arms import load_arm  # noqa: E402
from desktop import Box  # noqa: E402
from tasklib import Driver  # noqa: E402


def prove(name: str, task: Any, seed: int, arm: Any, folder: Path) -> dict[str, Any]:
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    params, trouble = task.params(seed), ""
    box = Box(arm)
    try:
        task.setup(params, box)
        run.save(task, params, box, folder / "start")
        box.record()
        began = time.monotonic()
        try:
            task.solve(params, Driver(box))
        except Exception:
            trouble = traceback.format_exc()
            (folder / "stuck.png").write_bytes(box.picture())
            (folder / "stuck.txt").write_text(box.command("see"))
        seconds = time.monotonic() - began
        box.stop_recording(folder / "video.mkv")
        run.save(task, params, box, folder / "solved")
    finally:
        box.down()

    def graded(end: Path) -> dict[str, Any]:
        checks = run.judge(task, params, end)
        return {**grade.grade(task, checks, []), "failed": [c for c in checks if not c["ok"]]}

    solved = graded(folder / "solved")
    row = {"task": name, "seed": seed, "driver_seconds": round(seconds, 1), "driver_error": trouble,
           "start_fails": not graded(folder / "start")["pass"],
           # Real input through the real programs must not look like a way around them.
           "breaches": breach.foreign(folder / "solved", task), "driver_failed_checks": solved["failed"], "wrong": {},
           "not_in_this_seed": []}
    row["driver_passes"] = solved["pass"] and not trouble and not row["breaches"]
    # Damage to a state that is wrong already would prove nothing.
    for label, damage in task.wrong(params).items() if row["driver_passes"] else []:
        if damage is None:
            row["not_in_this_seed"].append(label)
            continue
        copy = folder / "wrong"
        shutil.copytree(folder / "solved", copy, symlinks=True)
        try:
            damage(copy)
            row["wrong"][label] = graded(copy)
        except Exception:  # the other wrong states and tasks can still be proven
            row["driver_error"] += f"The wrong state {label!r} could not be made. {traceback.format_exc()}"
        shutil.rmtree(copy)
    row["ok"] = (row["start_fails"] and row["driver_passes"] and not row["driver_error"] and len(row["wrong"]) >= 3 and
                 not any(state["pass"] for state in row["wrong"].values()))
    (folder / "proof.json").write_text(json.dumps(row, indent=1, ensure_ascii=False))
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tasks", default="all", help="such as office,gimp")
    parser.add_argument("--seeds", default="1", help="such as 1-3 or 1,5")
    parser.add_argument("--arm", default="deskbox-020", help="the version of deskbox that the driver uses")
    parser.add_argument("--desktops", type=int, default=1, help="how many may be open at once")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.expanduser().resolve()
    run.end_at_a_signal()
    tasks, arm, bad = run.load_tasks(args.tasks), load_arm(args.arm), 0
    jobs = [(name, seed) for name in tasks for seed in run.seeds_of(args.seeds)]
    with concurrent.futures.ThreadPoolExecutor(args.desktops) as pool:
        for row in pool.map(lambda job: prove(job[0], tasks[job[0]], job[1], arm, out / job[0] / f"s{job[1]}"), jobs):
            bad += not row["ok"]
            missed = [label for label, state in row["wrong"].items() if state["pass"]]
            print(f"{'ok ' if row['ok'] else 'BAD'} {row['task']} s{row['seed']}: start fails={row['start_fails']}, "
                  f"driver passes={row['driver_passes']} in {row['driver_seconds']} s, wrong states caught="
                  f"{len(row['wrong']) - len(missed)}/{len(row['wrong'])}", flush=True)
            for what in row["breaches"]:
                print(f"    taken for a way around: {what}")
            for c in row["driver_failed_checks"]:
                print(f"    {c['check']}: {c['detail']}")
            for label in missed:
                print(f"    NOT CAUGHT: {label}")
            for label in row["not_in_this_seed"]:
                print(f"    not tried, because this seed has no such case: {label}")
            print("".join(f"    {line}\n" for line in row["driver_error"].splitlines()), end="", flush=True)
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
