"""The scorecard of a suite: Pass, Partial and Fail, sub-scores, how the desktop was used, time and cost."""

import json
import math
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from run import finished

RANK = {"Fail": 0, "Partial": 1, "Pass": 2}
Row = dict[str, Any]


def table(head: list[str], body: list[list[Any]]) -> str:
    return "\n".join("| " + " | ".join(map(str, r)) + " |" for r in [head, ["---"] * len(head), *body])


def wilson(k: int, n: int) -> str:
    """The 95 percent interval of a share."""
    z, p = 1.96, k / n
    mid, half = p + z * z / 2 / n, z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n)
    return f"{(mid - half) / (1 + z * z / n):.0%} to {(mid + half) / (1 + z * z / n):.0%}"


def sign_test(a: int, b: int) -> float:
    """Two-sided p that both sides win equally often, from how often each did."""
    return min(1.0, 2 * sum(math.comb(a + b, k) for k in range(min(a, b) + 1)) / 2 ** (a + b))


def ran_out(row: Row) -> bool:
    """Not finished in time. That says that an arm was slow, and not that it could not do the work."""
    return bool(row["grade"] != "Pass" and row["ended"] == "wall time")


def grade_of(row: Row) -> str:
    return f"{row['grade']} (time)" if ran_out(row) else str(row["grade"])


def totals(rows: list[Row]) -> str:
    body = []
    for arm in sorted({r["arm"] for r in rows}):
        mine = [r for r in rows if r["arm"] == arm]
        k, n = sum(r["grade"] == "Pass" for r in mine), len(mine)
        body.append([arm, n, *(sum(r["grade"] == g for r in mine) for g in ("Pass", "Partial", "Fail")),
                     sum(map(ran_out, mine)), f"{k / n:.0%}, {wilson(k, n)}",
                     f"{statistics.mean(r['score'] for r in mine):.2f}", sum(bool(r["breaches"]) for r in mine),
                     f"{sum(r['cost_usd'] for r in mine):.2f}", f"{sum(r['agent_seconds'] for r in mine) / 3600:.1f}"])
    return table(["version", "runs", "Pass", "Partial", "Fail", "of these out of time", "share of Pass, 95% interval",
                  "mean score", "ways around", "$, list price", "hours"], body)


def each_task(rows: list[Row]) -> str:
    columns: dict[str, Callable[[Row], str]] = {
        "grade": grade_of,
        "score": lambda r: f"{r['score']:.2f}",
        "by eye, 0 to 10": lambda r: str(r["eye"]) if r["eye"] is not None else "-",
        "minutes": lambda r: f"{r['agent_seconds'] / 60:.0f}",
        "steps": lambda r: str(r["tool_calls"]),
        "of these scripts": lambda r: str(r["scripts"]),
        "inputs": lambda r: str(r["actions"]),
        "memory full": lambda r: str(r["compactions"]),
        "waited for a CPU": lambda r: f"{r['stalled']:.0%}",
        "$": lambda r: f"{r['cost_usd']:.2f}"}
    body = []
    for task, arm in sorted({(r["task"], r["arm"]) for r in rows}):
        mine = [r for r in rows if (r["task"], r["arm"]) == (task, arm)]
        body.append([task, arm, *(" / ".join(map(show, mine)) for show in columns.values())])
    return table(["task", "version", *columns], body)


def pairs(rows: list[Row], a: str, b: str) -> list[str]:
    at = {(r["arm"], r["task"], r["seed"]): r for r in rows}
    both = [(at[a, t, s], at[b, t, s]) for arm, t, s in sorted(at) if arm == a and (b, t, s) in at]
    gains = [RANK[y["grade"]] - RANK[x["grade"]] for x, y in both]
    better, worse = sum(g > 0 for g in gains), sum(g < 0 for g in gains)
    body = []
    for x, y in both:
        passed, together = x["pass"] and y["pass"], x["together"] and x["together"] == y["together"]
        body.append([x["task"], x["seed"], grade_of(x), grade_of(y),
                     *(f"{y[key] / x[key]:.2f}" if passed and (key != "agent_seconds" or together) else "-"
                       for key in ("cost_usd", "tool_calls", "agent_seconds"))])
    return [f"## {b} against {a}",
            f"The grade of {b} is better in {better} of {len(both)} pairs, worse in {worse}, and the same in "
            f"{len(both) - better - worse}. Two-sided sign test on the pairs that differ: "
            f"p = {sign_test(better, worse):.3f}.",
            f"Cost, steps and time are those of {b} divided by those of {a}, only where both passed, and time only "
            "where both ran at the same moment.",
            table(["task", "seed", a, b, "cost", "steps", "time"], body)]


def sub_scores(rows: list[Row], task: str) -> list[str]:
    mine = [r for r in rows if r["task"] == task]
    parts = list(dict.fromkeys(part for r in mine for part in r["parts"]))
    text = [f"### {task}", table(["version", "seed", "grade", *parts], [
        [r["arm"], r["seed"], grade_of(r), *(f"{r['parts'].get(part, 0):.2f}" for part in parts)] for r in mine])]
    failed = []
    for r in mine:
        what = [*(f"way around: {b}" for b in r["breaches"]), *(c["check"] for c in r["checks"] if not c["ok"])]
        if what:
            failed.append(f"- {r['arm']} seed {r['seed']}: " + "; ".join(what))
    return [*text, "\n".join(failed)] if failed else text


def scorecard(cells: list[Path], out: Path, skipped: list[str] = []) -> None:
    """cells are the folders OUT/TASK/sSEED/ARM@HASH of every run that was asked for, and skipped says what is missing
    beside their results."""
    rows, missing = [], []
    for where in cells:
        if folder := finished(where):
            eye = folder / "eye.json"
            rows.append({**json.loads((folder / "result.json").read_text()),
                         "eye": json.loads(eye.read_text())["score"] if eye.exists() else None})
        else:
            tries = sorted(where.glob("attempt-*/infra.json"))
            why = json.loads(tries[-1].read_text())["cause"][:200] if tries else "never started"
            missing.append(f"- {'/'.join(where.relative_to(out).parts)}: {why}")
    text = ["# Scorecard"]
    if rows:
        text += [totals(rows), "## Each task", each_task(rows),
                 "One value for each run, in the order of the seeds. The judge by eye is another model that sees only "
                 "the task and the picture, and changes no grade. Steps are calls of a tool, and inputs are what was "
                 "done to the desktop. One script is one step, however much it does. Memory full: how often Claude "
                 "Code replaced what the agent had seen by a summary. Dollars are list prices."]
        if len(arms := sorted({r["arm"] for r in rows})) == 2:
            text += pairs(rows, *arms)
        text.append("## Sub-scores")
        for task in dict.fromkeys(r["task"] for r in rows):
            text += sub_scores(rows, task)
        text += ["## How the programs were used", "\n".join(
            f"- {r['task']} seed {r['seed']}, {r['arm']}: {r['use']['label']}. {r['use']['quote']}" for r in rows)]
    if missing:
        text += ["## Runs without a result", "They count nowhere. The same command runs them again.",
                 "\n".join(missing)]
    if skipped:
        text += ["## Skipped", "The same command tries these again.", "\n".join(f"- {what}" for what in skipped)]
    out.mkdir(parents=True, exist_ok=True)
    (out / "scorecard.md").write_text("\n\n".join(text) + "\n")
