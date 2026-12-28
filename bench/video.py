"""Videos of finished trials. The recording in the trial's folder is never changed.

  annotated.mp4   the whole trial with one line below the desktop: task, version, time, steps, cost
  highlight.mp4   only the parts where something happens, faster if need be, and at the end the picture that was made,
                  if the task is to make one
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from breach import lines

FPS, LINE = 15, 36  # of the recording; height of the line below the desktop
SECONDS = 100  # of a highlight, which somebody should watch to the end
MEGABYTES = 18  # of a highlight, small enough to attach to a message or an issue


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def stamp(seconds: float) -> str:
    return f"{int(seconds) // 3600}:{int(seconds) // 60 % 60:02}:{seconds % 60:05.2f}"


def length(video: Path) -> float:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                          check=True, capture_output=True, text=True)
    return float(done.stdout)


def subtitles(folder: Path, seconds: float) -> str:
    """One line of text for each second of the recording."""
    row = json.loads((folder / "result.json").read_text())
    began = row["recording_began"]
    steps, costs = [c["t"] - began for c in lines(folder / "calls.jsonl")], lines(folder / "spending.jsonl")
    version = re.sub(r"^deskbox-(\d)(\d)(\d)$", r"deskbox \1.\2.\3", row["arm"])
    title = f"{row['task']}, seed {row['seed']}     {version}"
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: {800 + LINE}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, Alignment, MarginL, MarginR, MarginV, BorderStyle, Outline, Shadow
Style: L,DejaVu Sans,20,&H00FFFFFF,1,14,0,7,1,0,0
Style: R,DejaVu Sans Mono,20,&H00FFFFFF,3,0,14,7,1,0,0

[Events]
Format: Start, End, Style, Text
"""
    events = [f"Dialogue: 0:00:00.00,{stamp(seconds + 1)},L,{title}"]
    for second in range(int(seconds) + 1):
        done = sum(t <= second for t in steps)
        cost = next((c["cost"] for c in reversed(costs) if c["t"] - began <= second), 0.0)
        events.append(f"Dialogue: {stamp(second)},{stamp(second + 1)},R,{clock(second)}   step {done}   ${cost:.2f}")
    return head + "\n".join(events) + "\n"


def busy(folder: Path, seconds: float) -> list[tuple[float, float]]:
    """The parts of the recording around the agent's input, and the last seconds. Looking alone changes nothing."""
    began = json.loads((folder / "result.json").read_text())["recording_began"]
    found: list[tuple[float, float]] = [(0.0, 2.0)]
    for call in [c for c in lines(folder / "calls.jsonl") if c["actions"]]:
        start = max(0.0, call["t"] - began - 0.2)
        end = min(seconds, call["t"] - began + call["seconds"] + 0.8)
        if start <= found[-1][1]:
            found[-1] = (found[-1][0], max(found[-1][1], end))
        else:
            found.append((start, end))
    last = max(found[-1][1], seconds - 3)
    return [*found, (last, seconds)] if last < seconds else found


def shown_last(made: Path) -> bytes | None:
    """The picture that the agent made, as a container read it, or nothing if nobody can open it."""
    from reading import picture  # type: ignore[import-not-found]  # beside the tasks, which are loaded by now

    try:
        return bytes(picture(made.read_bytes()))
    except RuntimeError:
        return None


def encode(folder: Path, out: Path, highlight: bool, look: dict[str, Any]) -> None:
    source = folder / "video.mkv"
    seconds, inputs = length(source), ["-i", str(source.resolve())]
    chain = f"[0:v]fps={FPS},pad=1280:{800 + LINE}:0:0:color=0x202020,ass=line.ass"
    rate = ["-crf", "23"]
    if highlight:
        parts = busy(folder, seconds)
        speed = max(1.0, sum(b - a for a, b in parts) / SECONDS)
        chain += (",select='" + "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in parts) + "'"
                  f",setpts=N/{FPS * speed:.4f}/TB,fps=30")
        # Below the limit whatever the pictures are: the peak rate alone fills no more than 95 percent of it.
        shown = sum(b - a for a, b in parts) / speed
        most = f"{min(int(MEGABYTES * 8e6 * 0.95 / (shown + 5) / 1000), 4000)}k"
        rate += ["-maxrate", most, "-bufsize", most]
    chain += ",format=yuv420p"
    made = folder / "final" / look["picture"].lstrip("/") if highlight and look else None
    last = shown_last(made) if made and made.is_file() else None
    if last:
        inputs += ["-loop", "1", "-t", "3", "-i", "last.png"]
        tall = 800 + LINE
        chain += (f",setsar=1[a];[1:v]scale=1280:{tall}:force_original_aspect_ratio=decrease,"
                  f"pad=1280:{tall}:(ow-iw)/2:(oh-ih)/2:color=0x202020,setsar=1,fps=30,format=yuv420p[b];"
                  "[a][b]concat=n=2:v=1")
    part = out.with_suffix(".part.mp4")
    with tempfile.TemporaryDirectory(prefix="bench-video-") as scratch:
        (Path(scratch) / "line.ass").write_text(subtitles(folder, seconds))
        (Path(scratch) / "last.png").write_bytes(last or b"")
        subprocess.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", chain + "[v]", "-map", "[v]", "-an",
                        "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", *rate, "-movflags", "+faststart",
                        str(part.resolve())], check=True, cwd=scratch)
    part.rename(out)
    print(f"{out}  {length(out):.0f} s, {out.stat().st_size / 1e6:.1f} MB", flush=True)


def make_all(trials: list[Path], tasks: dict[str, Any]) -> list[str]:
    """Returns what was skipped, and why."""
    skipped = []
    for trial in trials:
        look = getattr(tasks[json.loads((trial / "result.json").read_text())["task"]], "LOOK", {})
        for name in ("annotated", "highlight"):
            if not (out := trial / f"{name}.mp4").exists():
                try:
                    encode(trial, out, name == "highlight", look)
                except Exception as error:  # such as a recording that broke off
                    where = '/'.join(trial.parts[-4:])
                    skipped.append(f"No {name} video: {where}: {type(error).__name__}: {str(error)[-300:]}")
    return skipped
