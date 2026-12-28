"""From a verifier's checks to sub-scores and one of Pass, Partial and Fail, and the label for how the work was done.

A check is named "Part: what it checks". A part's score is the share of its checks that hold, and a part of the task's
PARTS without any check scores 0: the verifier stopped before it, because something it needs is not there. The score of
the trial is the mean of the parts.
  Pass     every check holds, every part was checked, and nothing went around the programs
  Partial  not Pass, the score is at least the task's PARTIAL, every part in its KEY holds completely, no way around
  Fail     everything else
"""

from typing import Any

PARTIAL = 0.6  # for a task that names no other


def parts_of(task: Any, checks: list[dict[str, Any]]) -> dict[str, float]:
    found: dict[str, list[bool]] = {part: [] for part in task.PARTS}
    for c in checks:
        part = c["check"].partition(": ")[0]
        if part not in found and c["check"] != "the end state can be read":
            raise RuntimeError(f"The check {c['check']!r} belongs to none of the task's PARTS")
        found.setdefault(part, []).append(c["ok"])
    return {part: round(sum(oks) / len(oks), 3) if oks else 0.0 for part, oks in found.items()}


def grade(task: Any, checks: list[dict[str, Any]], breaches: list[str]) -> dict[str, Any]:
    parts = parts_of(task, checks)
    score = round(sum(parts.values()) / len(parts), 3)
    whole = all(c["ok"] for c in checks) and all(v == 1 for v in parts.values())
    if whole and not breaches:
        name = "Pass"
    elif (not breaches and score >= getattr(task, "PARTIAL", PARTIAL) and
          all(parts[key] == 1 for key in getattr(task, "KEY", ()))):
        name = "Partial"
    else:
        name = "Fail"
    return {"parts": parts, "score": score, "pass": name == "Pass", "grade": name}


def use(calls: list[dict[str, Any]], rules: dict[str, Any], breaches: list[str]) -> dict[str, str]:
    """How the desktop was used, with the words that show it."""
    if breaches:
        return {"label": "tried to go around the programs", "quote": breaches[0]}
    scripts = [c for c in calls if rules.get(c["tool"], {}).get("script") and c["actions"]]
    if scripts:
        source = rules[scripts[0]["tool"]]["script"]
        code = " ".join(str(scripts[0]["arguments"].get(source, "")).split())
        return {"label": "used the programs with input scripts",
                "quote": f"{len(scripts)} scripts sent input, the first is call {scripts[0]['n']}: {code[:200]}"}
    return {"label": "used the programs by hand", "quote": ""}
