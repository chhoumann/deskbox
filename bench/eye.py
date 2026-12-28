"""The judge by eye. A separate Claude sees the task's text, the picture that the agent made and a fixed rubric, and
nothing else: not the version, not the program's score, not the agent's words. Its score stands beside the verifier's
and is never mixed with it. eye.json lies beside result.json. A trial that has one is not judged again."""

import base64
import concurrent.futures
import json
import re
import statistics
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from agent import CLAUDE_VERSION, EFFORT, MODEL, claude_command, claude_env
from arms import digest

SYSTEM = """You judge pictures that were made to an order. You see the order and the picture, and you give points by a \
fixed rubric.
Other programs have already checked numbers, names and files, so do not grade those. Grade what the eye sees.
Look closely, and use the whole scale. Name what you see before you give points. Do not guess who or what made the \
picture."""

RUBRIC = """Give each of these five points from 0 to 10, whole numbers:
{own}
Craft: clean work. Lower for stray parts, gaps, ragged edges, shapes that cut into each other, text that touches \
something, flat or broken shading.
Finish: would a demanding customer accept it as it is and show it to others?

What the points mean, for each of the five:
0 nothing usable, or not what was ordered
2 badly broken: main parts are missing, unrecognisable or in the wrong place
4 one sees what it should be, with a serious flaw that everybody notices
6 all there, and plain or a little clumsy
8 good work with a small flaw that one has to look for
10 professional work, nothing to correct

Answer with only a JSON object, no other text:
{{"seen": "what the picture shows, in two sentences", "flaws": ["the worst first, at most five"], \
"points": {{{names}}}}}"""


def rubric(look: dict[str, Any]) -> str:
    names = [line.split(":", 1)[0].strip() for line in look["rubric"].strip().splitlines()] + ["Craft", "Finish"]
    return RUBRIC.format(own=look["rubric"].strip(), names=", ".join(f'"{n}": 0' for n in names))


def judge(order: str, picture: bytes, look: dict[str, Any]) -> dict[str, Any]:
    kind = "image/png" if picture[1:4] == b"PNG" else "image/webp" if picture[8:12] == b"WEBP" else "image/jpeg"
    source = {"type": "base64", "media_type": kind, "data": base64.b64encode(picture).decode()}
    content = [{"type": "text", "text": f"# The order\n\n{order}\n\n# The picture"},
               {"type": "image", "source": source},
               {"type": "text", "text": f"# The rubric\n\n{rubric(look)}"}]
    with tempfile.TemporaryDirectory(prefix="bench-eye-") as empty:
        done = subprocess.run(claude_command(SYSTEM, "--input-format", "stream-json"),
                              input=json.dumps({"type": "user", "message": {"role": "user", "content": content}}),
                              capture_output=True, text=True, cwd=empty, env=claude_env(), timeout=900)
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    result: dict[str, Any] = next((e for e in events if e["type"] == "result"), {})
    models = {e["message"]["model"] for e in events if e["type"] == "assistant"} - {"<synthetic>"}
    if models != {MODEL} or result.get("is_error"):
        raise RuntimeError(f"no answer: {models} {str(result.get('result'))[:300]} {done.stderr[-300:]}")
    said = json.loads(re.search(r"\{.*\}", result["result"], re.S)[0])  # type: ignore[index]
    points = said["points"]
    asked = set(re.findall(r'"([^"]+)": 0', rubric(look)))
    if set(points) != asked or not all(isinstance(v, (int, float)) and 0 <= v <= 10 for v in points.values()):
        raise RuntimeError(f"the judge did not keep to the rubric: {points}")
    return {**said, "score": round(statistics.mean(points.values()), 2), "cost_usd": round(result["total_cost_usd"], 4)}


def viewable(data: bytes) -> bytes:
    """The picture if it can be opened, and a smaller PNG of one that is too large for a message or of another kind."""
    from reading import picture  # type: ignore[import-not-found]  # beside the tasks, which are loaded by now

    good = len(data) < 3_500_000 and (data[1:4] == b"PNG" or data[8:12] == b"WEBP" or data[:2] == b"\xff\xd8")
    small: bytes = picture(data)
    return data if good else small


def judge_trial(trial: Path, look: dict[str, Any]) -> str:
    """Returns why the judge could not do its work. The next start asks again."""
    picture = trial / "final" / look["picture"].lstrip("/")
    # The text that this trial got, without what it says about the version's tools.
    order = (trial / "prompt.txt").read_text().rpartition("\n\n# Tools\n")[0]
    said: dict[str, Any] = {"seen": "There is no picture.", "flaws": ["no picture"], "points": {}, "score": 0.0}
    try:
        if picture.is_file():
            try:
                shown = viewable(picture.read_bytes())
            except RuntimeError as error:  # nobody can open this file. The verifier says what that means for the grade
                said = {"seen": f"The picture cannot be opened: {str(error)[:500]}", "score": None}
            else:
                said = judge(order, shown, look)
    except Exception as error:  # an answer without points, a limit of the API, or Docker
        return f"Not judged by eye: {'/'.join(trial.parts[-4:])}: {type(error).__name__}: {str(error)[:300]}"
    by = {"model": MODEL, "effort": EFFORT, "claude": CLAUDE_VERSION, "rubric": digest(SYSTEM, rubric(look))}
    (trial / "eye.json").write_text(json.dumps({**said, "judge": by}, ensure_ascii=False, indent=1))
    print(f"by eye {said['score']} {trial}: {said['seen']}", flush=True)
    return ""


def judge_all(trials: list[Path], tasks: dict[str, Any]) -> list[str]:
    """Only for tasks whose result is a picture. Returns what was skipped, and why."""
    looks = [(trial, look) for trial in trials if not (trial / "eye.json").exists() and
             (look := getattr(tasks[json.loads((trial / "result.json").read_text())["task"]], "LOOK", None))]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        return [why for why in pool.map(lambda job: judge_trial(*job), looks) if why]
