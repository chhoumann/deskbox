"""The agent under test: headless Claude Code with no tools but the arm's, in an empty folder."""

import base64
import functools
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from arms import CACHE, HERE, Arm
from desktop import Box, Infra

MODEL, EFFORT = "claude-opus-5-6", "high"
CLAUDE_VERSION = "2.1.358"  # fixed like the images, or an update on the host would split a suite in two
# npm's own hash of the package with the program for x86_64, the only computers that deskbox runs on.
CLAUDE_SHA512 = "hJzq7K+oWwLZAe6VlpCAvk2WE3ZQKybzSveBE3a+9VD5ICQHkoc+J5wu1aiabJuTafMImHES9i9CQYI6LfF1KA=="
OUTAGE_SECONDS = 900  # Claude Code gives up after ten tries of its own, which take about this long
SYSTEM = """You operate Linux desktops through the tools you are given. They are the only way to reach the desktop.
Work on your own until the task is finished: nobody can answer questions. Work only through the apps on the screen, as \
a person at the desktop would: no scripting consoles, developer tools or terminals inside apps, and no editing of an \
app's data behind its back. What counts is the real end state in the apps and files, so check it before you finish.
End with exactly one last line: "RESULT: DONE" if everything asked for is done and checked, or "RESULT: NOT DONE - \
why"."""


class Refused(Infra):
    """The API takes no more work: no sign-in, no credit, or a limit that outlasts Claude Code's own ten retries."""


class NoTools(Infra):
    """The arm's server did not offer its tools, so the agent could not have done anything."""


@functools.cache
def claude() -> str:
    """This version of Claude Code, kept apart from the one that the host uses and updates."""
    kept = CACHE / f"claude-{CLAUDE_VERSION}"
    if not kept.exists():
        package = "claude-code-linux-x64"
        address = f"https://registry.npmjs.org/@anthropic-ai/{package}/-/{package}-{CLAUDE_VERSION}.tgz"
        print(f"Fetching Claude Code {CLAUDE_VERSION} once", file=sys.stderr, flush=True)
        data = urllib.request.urlopen(address).read()
        if base64.b64encode(hashlib.sha512(data).digest()).decode() != CLAUDE_SHA512:
            raise SystemExit(f"{address} is not the file that was expected")
        program = tarfile.open(fileobj=io.BytesIO(data)).extractfile("package/claude")
        assert program
        CACHE.mkdir(parents=True, exist_ok=True)
        fresh = kept.with_suffix(f".{os.getpid()}")
        fresh.write_bytes(program.read())
        fresh.chmod(0o755)
        fresh.rename(kept)
    return str(kept)


# What Claude Code signs in with, besides the login that it keeps in its own folder. The proxy does not pass these on.
SIGN_IN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
           "CLAUDE_CONFIG_DIR")
# What a program needs to run and to call Docker.
HOST = ("PATH", "HOME", "LANG", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "XDG_RUNTIME_DIR")


def environment(*names: str) -> dict[str, str]:
    return {name: os.environ[name] for name in names if name in os.environ}


def claude_command(system: str, *more: str) -> list[str]:
    """Claude Code with nothing of the host's but its sign-in: no settings, instructions, tools, skills or memory."""
    return [claude(), "-p", "--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config", "--tools", "",
            "--system-prompt", system, "--model", MODEL, "--effort", EFFORT, "--no-session-persistence",
            "--output-format", "stream-json", "--verbose", *more]


def claude_env(**more: str) -> dict[str, str]:
    return {**environment(*HOST, *SIGN_IN), "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1", "ENABLE_TOOL_SEARCH": "false",
            # After a refusal Claude Code would go on with an older model, which is not the one under test.
            "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1", "CLAUDE_CODE_NO_MODEL_FALLBACK": "1", **more}


def prompt_for(task: Any, params: dict[str, Any], arm: Arm, box: Box) -> str:
    return (f"{task.prompt(params).strip()}\n\n# Tools\nYour desktop has the id {box.id}. It is 1280x800 pixels. "
            f"{arm.about.strip()}")


class Clock:
    """The time the agent has used. From a request that the API failed until the next answer it stands still."""

    def __init__(self) -> None:
        self.began = self.progress = time.monotonic()
        self.lost = 0.0
        self.failing: float | None = None

    def event(self, retry: bool) -> None:
        now = time.monotonic()
        if retry:
            self.failing = self.failing or self.progress
            return
        if self.failing:
            self.lost += now - self.failing
            self.failing = None
        self.progress = now

    def used(self) -> float:
        return (self.failing or time.monotonic()) - self.began - self.lost

    def outage(self) -> float:
        return time.monotonic() - self.failing if self.failing else 0


def from_outside(result: dict[str, Any]) -> bool:
    """An API error that the arm cannot have caused. Too long a context, too large a request or a refused picture can
    come from the arm, so they count against it."""
    status, kind = result.get("api_error_status"), result.get("api_error")
    if status is not None:
        return status in (401, 402, 403, 404, 408, 429) or status >= 500
    return bool(kind) and not re.search("invalid|too_large|too_long|prompt|image|max_output|refus", str(kind))


def run_agent(task: Any, params: dict[str, Any], arm: Arm, box: Box, out: Path) -> dict[str, Any]:
    """Returns what the agent said and used, and how it ended."""
    work = CACHE / "empty"  # one folder for all trials, because Claude Code keeps a note of each folder it was used in
    work.mkdir(parents=True, exist_ok=True)
    command = [part.replace("{desktop}", box.id) for part in arm.command]
    config = {"out": str(out), "desktop": box.id, "command": command, "environment": environment(*HOST),
              "tools": arm.tools}
    (out / "proxy.json").write_text(json.dumps(config, indent=1))
    prompt = prompt_for(task, params, arm, box)
    (out / "prompt.txt").write_text(prompt)
    proxy = {"command": sys.executable, "args": [str(HERE / "proxy.py"), str(out / "proxy.json")]}
    # A request that hangs has to fail well inside the shortest trial, or it looks like a slow arm.
    env = claude_env(MAX_MCP_OUTPUT_TOKENS="100000", MCP_TOOL_TIMEOUT=str(task.SECONDS * 1000), API_TIMEOUT_MS="180000")
    command = ["setpriv", "--pdeathsig", "KILL", *claude_command(
        SYSTEM, "--mcp-config", json.dumps({"mcpServers": {"desktop": proxy}}), "--allowedTools", "mcp__desktop",
        "--include-partial-messages")]
    with (out / "claude.stderr").open("wb") as errors:
        child = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=errors, start_new_session=True)
    assert child.stdin and child.stdout
    child.stdin.write(prompt.encode())
    child.stdin.close()
    clock, stopped = Clock(), ""

    def watch() -> None:
        nonlocal stopped
        while child.poll() is None and not stopped:
            if clock.used() > task.SECONDS or clock.outage() > OUTAGE_SECONDS:
                stopped = "outage" if clock.failing else "wall time"
                return os.killpg(child.pid, signal.SIGKILL)
            time.sleep(0.25)

    threading.Thread(target=watch, daemon=True).start()
    expected = {f"mcp__desktop__{name}" for name in arm.tools}
    usage: dict[str, dict[str, int]] = {}
    said, result, tools, retries, refused, compactions, current = "", {}, set(), 0, 0, 0, ""
    try:
        with (out / "transcript.jsonl").open("w") as transcript:
            for raw in child.stdout:
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if event["type"] == "stream_event":  # only for the usage, which a cut-off trial reports nowhere else
                    clock.event(retry=False)
                    part = event["event"]
                    if part["type"] == "message_start":
                        current = part["message"]["id"]
                        usage[current] = dict(part["message"]["usage"])
                    elif part["type"] == "message_delta":
                        usage[current].update({k: v for k, v in part["usage"].items() if v is not None})
                        with (out / "spending.jsonl").open("a") as file:  # for the line in the video
                            file.write(json.dumps({"t": time.time(), "cost": price(usage)}) + "\n")
                    continue
                strip_images(event)
                transcript.write(json.dumps(event) + "\n")
                if event["type"] == "system" and event.get("subtype") == "api_retry":
                    retries += 1
                    refused = event.get("error_status") or 0  # why the API does not answer at the moment
                    clock.event(retry=True)
                    continue
                if event["type"] == "system" and event.get("subtype") == "compact_boundary":
                    compactions += 1  # its memory was full and was summed up
                if event["type"] == "system" and event.get("subtype") == "init":
                    tools = set(event["tools"])
                    if tools - expected:
                        raise RuntimeError(f"The agent had tools outside the arm: {sorted(tools - expected)}")
                    if expected - tools:
                        os.killpg(child.pid, signal.SIGKILL)
                        log = out / "server.log"
                        raise NoTools(f"{arm.name}: the server did not offer {sorted(expected - tools)}. "
                                      f"{log.read_text(errors='replace')[-800:] if log.exists() else ''}")
                elif event.get("subtype") == "model_refusal_fallback" or (
                        event["type"] == "assistant" and event["message"]["model"] not in (MODEL, "<synthetic>")):
                    stopped = "model refusal"
                    os.killpg(child.pid, signal.SIGKILL)
                    break
                elif event["type"] == "assistant" and event["message"]["model"] != "<synthetic>":
                    clock.event(retry=False)
                    message = event["message"]["id"]
                    usage.setdefault(message, event["message"]["usage"])
                    for block in event["message"]["content"]:
                        if block["type"] == "text":
                            said = block["text"]
                elif event["type"] == "user":
                    clock.event(retry=False)
                elif event["type"] == "result":
                    result = event
    finally:
        if child.poll() is None:
            child.wait()
    text = str(result.get("result", ""))
    trouble = f"{result.get('api_error')} {result.get('api_error_status')} {text[:300]}"
    if stopped == "outage" or (not stopped and from_outside(result)):
        status = result.get("api_error_status") if result else refused
        kind = Refused if status in (401, 402, 403, 429) or result.get("api_error") == "no_credential" else Infra
        raise kind(f"API: {trouble if result else f'no answer for {OUTAGE_SECONDS} s, the last one was {refused}'}")
    if not stopped and not result:
        raise Infra(f"claude ended without a result: {(out / 'claude.stderr').read_text(errors='replace')[-500:]}")
    if not usage and not stopped and not result.get("api_error"):
        raise Infra(f"claude ended before its first message: {text[:300]}")
    lines = [line for line in (text or said).strip().splitlines() if line.strip()]
    claim = re.sub(r"[*`\"']", "", lines[-1]).strip() if lines else ""
    spent = {k: sum(u.get(k) or 0 for u in usage.values()) for k in (
        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
    if by_model := result.get("modelUsage", {}).get(MODEL):  # complete, also for output, when the run ended normally
        spent = {"input_tokens": by_model["inputTokens"], "output_tokens": by_model["outputTokens"],
                 "cache_read_input_tokens": by_model["cacheReadInputTokens"],
                 "cache_creation_input_tokens": by_model["cacheCreationInputTokens"]}
    # Used only for a trial that was cut off and reported no cost. What the last, unfinished message had written by then
    # is not in it.
    estimate = price({"all": spent})
    if stopped:
        ended = stopped
    elif result.get("stop_reason") == "refusal":  # comes as an error when the switch to another model is off
        ended = "model refusal"
    elif result.get("api_error") or result.get("is_error"):
        ended = f"API refused the request: {trouble}"[:200]
    else:
        ended = "agent"
    said_done = re.match(r"RESULT:\s*(NOT )?DONE\b", claim, re.I)
    return {"agent_seconds": round(clock.used(), 1), "api_lost_seconds": round(clock.lost, 1), "api_retries": retries,
            "compactions": compactions, "messages": len(usage), **spent, "cost_is_estimate": not result,
            "cost_usd": round(result["total_cost_usd"], 4) if result else estimate, "claim_text": claim[:300],
            "claim": "none" if not said_done else "not done" if said_done[1] else "done", "ended": ended}


def price(usage: dict[str, dict[str, Any]]) -> float:
    """List price in dollars per million tokens, which fits the cost of finished trials exactly."""
    rates = {"input_tokens": 4, "output_tokens": 20, "cache_read_input_tokens": 0.2, "cache_creation_input_tokens": 5}
    return round(sum((u.get(kind) or 0) * rate for u in usage.values() for kind, rate in rates.items()) / 1e6, 4)


def strip_images(node: Any) -> None:
    """The proxy saved the pictures as files already."""
    if isinstance(node, dict):
        if isinstance(node.get("data"), str) and len(node["data"]) > 1000:
            node["data"] = f"({len(node['data'])} characters, see shots/)"
        for value in node.values():
            strip_images(value)
    elif isinstance(node, list):
        for value in node:
            strip_images(value)
