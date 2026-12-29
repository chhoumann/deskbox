#!/usr/bin/env python3
"""The only MCP server the agent under test sees. It stands in front of an arm's own server, shows only the tools and
arguments the arm allows, and logs every call. Usage: proxy.py CONFIG.json

An allow-list is needed because deskbox's own exec, launch and up would let an agent write the expected file directly.
"""

import base64
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

config: dict[str, Any] = json.loads(Path(sys.argv[1]).read_text())
out = Path(config["out"])
desktop: str = config["desktop"]
tools: dict[str, dict[str, Any]] = config["tools"]
writing, logging = threading.Lock(), threading.Lock()


def say(message: dict[str, Any]) -> None:
    with writing:
        print(json.dumps(message), flush=True)


def log(entry: dict[str, Any]) -> None:
    with logging, (out / "calls.jsonl").open("a") as file:
        file.write(json.dumps(entry) + "\n")


class Server:
    """The arm's MCP server. Claude Code's sign-in is in the environment of this program, and must not get further."""

    def __init__(self, command: list[str]) -> None:
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=(out / "server.log").open("ab"),
                                        env=config["environment"])
        self.waiting: dict[int, dict[str, Any]] = {}
        self.arrived = threading.Condition()
        self.next = 0
        threading.Thread(target=self.read, daemon=True).start()
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "bench", "version": "1"}})
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def write(self, message: dict[str, Any]) -> None:
        assert self.process.stdin
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def read(self) -> None:
        assert self.process.stdout
        for line in self.process.stdout:
            message = json.loads(line)
            if "id" in message and "method" not in message:
                with self.arrived:
                    self.waiting[message["id"]] = message
                    self.arrived.notify_all()
        with self.arrived:
            self.next = -1
            self.arrived.notify_all()

    def ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self.arrived:
            if self.next < 0:
                return {"error": {"code": -32000, "message": "The arm's MCP server has ended"}}
            self.next += 1
            request = self.next
            self.write({"jsonrpc": "2.0", "id": request, "method": method, "params": params})
            self.arrived.wait_for(lambda: request in self.waiting or self.next < 0)
            return self.waiting.pop(request, {"error": {"code": -32000, "message": "The arm's MCP server has ended"}})


def listed() -> list[dict[str, Any]]:
    offered = {t["name"]: t for t in server.ask("tools/list", {})["result"]["tools"]}
    if missing := set(tools) - set(offered):
        raise SystemExit(f"The arm allows tools its server does not have: {sorted(missing)}")
    shown = []
    for name, rule in tools.items():
        tool = dict(offered[name])
        properties = tool["inputSchema"]["properties"]
        for hidden in rule.get("hide", []):
            properties.pop(hidden)
        if "desktop" in properties:  # deskbox's text names a tool that no arm has
            properties["desktop"]["description"] = "Desktop id"
        shown.append({k: tool[k] for k in ("name", "description", "inputSchema") if k in tool})
    return shown


def call(request: Any, params: dict[str, Any], number: int, previous: threading.Thread | None) -> None:
    """Calls run in the order they came, and this program goes on reading meanwhile."""
    if previous:
        previous.join()
    name, arguments = params.get("name", ""), dict(params.get("arguments") or {})
    entry = {"n": number, "t": time.time(), "tool": name, "arguments": arguments}
    rule, refused = tools.get(name, {}), ""
    if name not in tools:
        refused = f"Unknown tool {name!r}"
    elif hidden := set(arguments) & set(rule.get("hide", [])):
        refused = f"Unknown argument {', '.join(sorted(hidden))}"
    elif (wanted := arguments.get("desktop", desktop)) != desktop:
        refused = f"No desktop {wanted!r}. Yours: {desktop}"
    if refused:
        reply: dict[str, Any] = {"result": {"content": [{"type": "text", "text": refused}], "isError": True}}
    else:
        reply = server.ask("tools/call", {"name": name, "arguments": arguments})
    result = reply.get("result", {})
    content, meta = result.get("content", []), result.get("_meta", {})
    for i, part in enumerate((p for p in content if p["type"] == "image"), 1):
        (out / "shots").mkdir(exist_ok=True)
        (out / "shots" / f"{number:04}{f'-{i}' if i > 1 else ''}.png").write_bytes(base64.b64decode(part["data"]))
    text = "\n".join(p["text"] for p in content if p["type"] == "text")
    if "script" in rule:  # the source tells little, so its server says what it typed
        entry["typed"] = meta.get("typed")
    log({**entry, "actions": 0 if refused else meta.get("actions", rule.get("actions", 1)),
         "seconds": round(time.time() - entry["t"], 3), "refused": bool(refused),
         "error": bool(result.get("isError") or "error" in reply), "text": text or reply.get("error")})
    say({"jsonrpc": "2.0", "id": request, **{k: reply[k] for k in ("result", "error") if k in reply}})


server = Server(config["command"])
shown_tools = listed()
(out / "tools.json").write_text(json.dumps(shown_tools, indent=1))
latest: threading.Thread | None = None
calls = 0
for raw in sys.stdin.buffer:
    message = json.loads(raw)
    method, request = message.get("method"), message.get("id")
    if method == "initialize":
        say({"jsonrpc": "2.0", "id": request, "result": {
            "protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}},
            "serverInfo": {"name": "desktop", "version": "1"}}})
    elif method == "tools/list":
        say({"jsonrpc": "2.0", "id": request, "result": {"tools": shown_tools}})
    elif method == "tools/call":
        calls += 1
        latest = threading.Thread(target=call, args=(request, message["params"], calls, latest), daemon=True)
        latest.start()
    elif method == "ping":
        say({"jsonrpc": "2.0", "id": request, "result": {}})
    elif request is not None:
        say({"jsonrpc": "2.0", "id": request, "error": {"code": -32601, "message": f"No method {method}"}})
