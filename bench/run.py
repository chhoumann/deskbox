"""Runs trials. One trial is one arm x one task x one seed, on a fresh desktop: an agent works, the desktop is recorded,
and a verifier reads what the agent left.

Every desktop is held by this process: it ends when this process ends, also by SIGKILL."""

import concurrent.futures
import json
import os
import random
import signal
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import audit
import breach
import grade
from agent import CLAUDE_VERSION, EFFORT, HOST, MODEL, SYSTEM, NoTools, Refused, environment, run_agent
from arms import HERE, Arm, digest, git, module
from desktop import Box, Infra

TASKS = HERE / "tasks"
DESKTOP_GB = 4  # what a desktop may use: the memory limit of its container
TRIES = 3  # for a trial that the infrastructure breaks, in one start of the suite
PRICES = "3 to 19 dollars of Claude Opus 5.6 at list price, 8 on average"  # for one run, in our 24
RUNNER = digest(*(HERE / f"{n}.py" for n in ("run", "agent", "arms", "audit", "breach", "deskbox", "desktop", "grade",
                                             "proxy", "tasklib", "tasks/reading")),
                SYSTEM, MODEL, EFFORT, CLAUDE_VERSION)
stopping = threading.Event()


# ------------------------------------------------------------------ tasks


def helpers(source: str) -> list[Path]:
    """What lies beside a task that its text names, helpers and folders, and what these name in turn."""
    found: dict[str, Path] = {}
    texts = [source]
    while texts:
        text = texts.pop()
        for p in TASKS.iterdir():
            if p.stem in text and p.name not in found and not p.name.startswith(("task_", "_", ".")):
                found[p.name] = p
                if p.suffix == ".py":
                    texts.append(p.read_text())
    return [found[name] for name in sorted(found)]


def load_tasks(names: str) -> dict[str, Any]:
    if str(TASKS) not in sys.path:
        sys.path.insert(0, str(TASKS))  # a task may import a helper beside it
    found = {p.stem.removeprefix("task_"): p for p in sorted(TASKS.glob("task_*.py"))}
    wanted = list(found) if names == "all" else names.split(",")
    if unknown := set(wanted) - set(found):
        raise SystemExit(f"No task {', '.join(sorted(unknown))}. There are: {', '.join(found)}")
    tasks = {n: module(found[n], f"task_{n}") for n in wanted}
    for name, task in tasks.items():
        task.FINGERPRINT = digest(found[name], *helpers(found[name].read_text()))
    return tasks


def end_at_a_signal() -> None:
    """Ctrl+C and SIGTERM end this process at once, in whatever it is. Its desktops and Claude Code end with it."""

    def end(number: int, _: object) -> None:
        # Not with print, which fails if the signal came during another print.
        os.write(1, b"\nStopped. The same command goes on from here.\n")
        os._exit(128 + number)

    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, end)


def seeds_of(text: str) -> list[int]:
    """41-43,50 is 41, 42, 43 and 50."""
    out: list[int] = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        out += range(int(first), int(last or first) + 1)
    return out


def judge(task: Any, params: dict[str, Any], end: Path) -> list[dict[str, Any]]:
    """Runs the task's verifier, in the readers' container if it opens the agent's files itself. A crash of it on a
    broken end state is a failed check, not a harness error. When a reader ran out of time or Docker failed, nothing is
    known about the end state: that is Infra, and it can be judged again."""
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: Any, detail: Any = "") -> bool:
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
        return bool(ok)

    try:
        if getattr(task, "CONTAINED", False):
            from reading import verified  # type: ignore[import-not-found]  # beside the tasks

            verified(task, params, end, check)
        else:
            task.verify(params, end, check)
    except Infra:
        raise
    except Exception as error:
        check("the end state can be read", False, f"{type(error).__name__}: {error}")
    if not checks:
        raise RuntimeError("The verifier made no checks")
    return checks


def save(task: Any, params: dict[str, Any], box: Box, end: Path) -> str:
    """Returns what went wrong while saving. An agent that closed or crashed an app can cause that, so it does not
    excuse the trial: the verifier judges what is there."""
    trouble = ""
    if hasattr(task, "collect"):
        try:
            task.collect(params, box)
        except Exception as error:
            trouble = f"collect: {error}"
    box.save(end)
    return trouble


def cut_off(arm: Arm, box: Box, out: Path, ended: float) -> None:
    """Logs the script that still ran when the agent was stopped. The proxy logs a call when it has the answer."""
    for name in (name for name, rule in arm.tools.items() if "script" in rule):
        typed, actions = audit.read(box.id, environment(*HOST))
        if typed != [] or actions:
            entry = {"n": len(breach.lines(out / "calls.jsonl")) + 1, "t": ended, "tool": name, "arguments": {},
                     "typed": typed, "actions": actions, "seconds": 0, "refused": False, "error": False,
                     "text": "The agent was stopped before this script ended"}
            with (out / "calls.jsonl").open("a") as file:
                file.write(json.dumps(entry) + "\n")


# ------------------------------------------------------------------ one trial


def cell(out: Path, arm: Arm, name: str, task: Any, seed: int) -> Path:
    """A changed arm, task, verifier, runner, image or model is another cell, so old results never stand in for it."""
    return out / name / f"s{seed}" / f"{arm.name}@{digest(RUNNER, arm.fingerprint, task.FINGERPRINT)[:8]}"


def finished(where: Path) -> Path | None:
    """The attempt with a result, if there is one."""
    return next((p.parent for p in sorted(where.glob("attempt-*/result.json"))), None)


class Together:
    """Trials that start their agents at the same moment, so that both arms of a pair meet the same load."""

    def __init__(self, size: int) -> None:
        self.id = os.urandom(4).hex()
        self.size = size
        self.barrier = threading.Barrier(size)

    def ready(self) -> bool:
        """Waits for the others. False when one of them did not get that far, and this one goes on alone."""
        try:
            self.barrier.wait(300)
            return self.size > 1
        except threading.BrokenBarrierError:
            return False


def trial(arm: Arm, name: str, task: Any, seed: int, out: Path, group: Together) -> dict[str, Any]:
    """Leaves result.json only when the trial counts."""
    out.mkdir(parents=True)
    params = task.params(seed)
    (out / "params.json").write_text(json.dumps(params, indent=1, ensure_ascii=False))
    row: dict[str, Any] = {"arm": arm.name, "task": name, "seed": seed, "started": time.time()}
    # Counts only once the trial is over: a runner that is stopped leaves this, and the trial starts again.
    (out / "infra.json").write_text(json.dumps({"cause": "the runner was stopped"}))
    try:
        box = Box(arm)
        try:
            began = time.monotonic()
            task.setup(params, box)
            row["setup_seconds"] = round(time.monotonic() - began, 1)
            box.record()
            row["recording_began"] = box.recording
            try:
                row["together"] = group.id if group.ready() else ""
                before, began = box.stalled(), time.monotonic()
                row.update(run_agent(task, params, arm, box, out))
                ended = time.time()
                # The share of the time in which something in the desktop waited for a CPU.
                row["stalled"] = round(max(0.0, box.stalled() - before) / (time.monotonic() - began), 3)
            finally:
                box.stop_recording(out / "video.mkv")
            row["save_trouble"] = save(task, params, box, out / "final")
            cut_off(arm, box, out, ended)  # now, because such a script can go on until its own limit
            for log in ("windows.log", "writes.jsonl"):  # without them nobody can tell how the work was done
                if not (out / "final/var/bench" / log).exists():
                    raise Infra(f"the desktop kept no {log}")
        finally:
            box.down()
    finally:
        group.barrier.abort()  # if this one failed before it was ready, the other need not wait
    row.update(tool_stats(out))
    row["versions"] = {**arm.versions, "benchmark": git("describe", "--always", "--dirty"), "model": MODEL,
                       "effort": EFFORT, "claude": CLAUDE_VERSION}
    (out / "unjudged.json").write_text(json.dumps(row, ensure_ascii=False))
    return conclude(arm, task, out)


def conclude(arm: Arm, task: Any, out: Path) -> dict[str, Any]:
    """Judges the end state that a trial left. If that cannot be done now, unjudged.json stays, and it is done later
    without another run of the agent."""
    row: dict[str, Any] = json.loads((out / "unjudged.json").read_text())
    params = json.loads((out / "params.json").read_text())
    breaches = breach.scan(out) + breach.foreign(out / "final", task)
    checks = judge(task, params, out / "final")
    row.update({**grade.grade(task, checks, breaches), "breaches": breaches, "checks": checks,
                "use": grade.use(breach.lines(out / "calls.jsonl"), arm.tools, breaches),
                "writers": breach.writers(out / "final", task.RESULTS)})
    part = out / "result.part"
    part.write_text(json.dumps(row, indent=1, ensure_ascii=False))
    part.rename(out / "result.json")
    (out / "infra.json").unlink()
    (out / "unjudged.json").unlink()
    return row


def tool_stats(out: Path) -> dict[str, Any]:
    calls = breach.lines(out / "calls.jsonl")
    return {"tool_calls": len(calls), "actions": sum(c["actions"] for c in calls),
            "scripts": sum("typed" in c for c in calls), "tool_errors": sum(c["error"] for c in calls),
            "tool_seconds": round(sum(c["seconds"] for c in calls), 1)}


# ------------------------------------------------------------------ all trials


def free_gb() -> float:
    line = next(line for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable"))
    return int(line.split()[1]) / 1e6


def wait_for_memory(desktops: int) -> None:
    said = False
    while not stopping.is_set() and free_gb() < DESKTOP_GB * desktops:
        if not said:
            print(f"waiting for memory: {free_gb():.0f} GB free", flush=True)
            said = True
        time.sleep(2)


def sweep(arms: dict[str, Arm], tasks: dict[str, Any], seeds: list[int], desktops: int, out: Path) -> None:
    """Runs every trial that has no result yet, the arms of a task and seed at the same moment."""
    shuffled = random.Random(1)
    toolless = dict.fromkeys(arms, 0)
    tries: dict[Path, int] = {}
    capacity, free = threading.Condition(), desktops

    def settled(arm: Arm, name: str, seed: int) -> bool:
        where = cell(out, arm, name, tasks[name], seed)
        return bool(finished(where)) or tries.get(where, 0) >= TRIES or toolless[arm.name] >= 2

    groups = []
    for name, seed in shuffled.sample(pairs := [(t, s) for s in seeds for t in tasks], len(pairs)):
        members = [a for a in arms.values() if not settled(a, name, seed)]
        shuffled.shuffle(members)
        groups += [(name, seed, members[i:i + desktops]) for i in range(0, len(members), desktops)]
    if trials := sum(len(members) for _, _, members in groups):
        print(f"{trials} trials to run. In our runs one used {PRICES}.", flush=True)

    def work(group: tuple[str, int, list[Arm]]) -> None:
        nonlocal free
        name, seed, members = group
        while not stopping.is_set():
            members = [a for a in members if not settled(a, name, seed)]
            if not members:
                return
            need = len(members)
            with capacity:
                while free < need and not stopping.is_set():
                    capacity.wait()
                free -= need
            try:
                wait_for_memory(need)
                if not stopping.is_set():
                    together = Together(need)
                    with concurrent.futures.ThreadPoolExecutor(need) as inner:
                        for done in [inner.submit(attempt, a, name, seed, together) for a in members]:
                            done.result()
            finally:
                with capacity:
                    free += need
                    capacity.notify_all()

    def attempt(arm: Arm, name: str, seed: int, together: Together) -> None:
        task = tasks[name]
        where = cell(out, arm, name, task, seed)
        waiting = next((p.parent for p in sorted(where.glob("attempt-*/unjudged.json"))), None)
        folder = waiting or where / f"attempt-{len(list(where.glob('attempt-*'))) + 1}"
        try:
            if waiting:
                together.barrier.abort()
                row = conclude(arm, task, folder)
            else:
                row = trial(arm, name, task, seed, folder, together)
            print(f"{row['grade'].upper()} {arm.name} {name} s{seed} score={row['score']} "
                  f"{row['agent_seconds']}s steps={row['tool_calls']} ${row['cost_usd']} {row['ended']}", flush=True)
        except Exception as error:
            known = isinstance(error, Infra)
            tries[where] = tries.get(where, 0) + 1
            state = "ended, and not judged yet: " if (folder / "unjudged.json").exists() else ""
            (folder / "infra.json").write_text(json.dumps({
                "cause": state + str(error)[:1000], "trace": "" if known else traceback.format_exc()}))
            print(f"INFRA {arm.name} {name} s{seed}: {str(error)[:300]}", flush=True)
            if isinstance(error, NoTools):
                toolless[arm.name] += 1
                if toolless[arm.name] == 2:
                    print(f"STOPPED {arm.name}: its server failed to offer its tools twice", flush=True)
            if not known:  # a mistake in the harness would break every trial that follows
                stopping.set()
                raise
            if isinstance(error, Refused):
                print("The API refuses work, by a usage limit or the sign-in. No new trial starts, and those that run "
                      "may finish. Run the same command again later to go on.", flush=True)
                stopping.set()

    with concurrent.futures.ThreadPoolExecutor(desktops) as pool:
        jobs = [pool.submit(work, group) for group in groups]
        while concurrent.futures.wait(jobs, timeout=1).not_done:
            pass  # a signal that comes just as a wait begins is seen only when that wait ends
        for job in jobs:
            job.result()
