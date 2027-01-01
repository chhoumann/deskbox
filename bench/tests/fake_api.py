"""A scripted Messages API, so that tests can run Claude Code without a model: fake_api.py PORT SCENARIO. It answers with
calls of the tool `see`, and from the fourth request on with what the scenario says. With FAKE_API_DUMP it writes each
request to that file."""

import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PORT, SCENARIO = int(sys.argv[1]), sys.argv[2]
ERRORS = {"overflow": (400, "invalid_request_error", "prompt is too long: 1012345 tokens > 1000000 maximum"),
          "bigreq": (413, "request_too_large", "Request exceeds the maximum size"),
          "badreq": (400, "invalid_request_error", "messages.5.content.0.image: Could not process image"),
          "limit": (429, "rate_limit_error", "slow down")}
ENDS = {"refusal": ("refusal", "I can't."), "maxtok": ("max_tokens", "cut"), "done": ("end_turn", "ok\nRESULT: DONE"),
        "die": ("end_turn", "ok\nRESULT: DONE"), "blip": ("end_turn", "ok\nRESULT: DONE")}
lock, requests = threading.Lock(), 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: Any) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("content-length", "0")
        self.end_headers()

    do_HEAD = do_GET

    def refuse(self, status: int, kind: str, message: str) -> None:
        body = json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def event(self, kind: str, **more: Any) -> None:
        self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **more})}\n\n".encode())

    def block(self, content: dict[str, Any], delta: dict[str, Any]) -> None:
        self.event("content_block_start", index=0, content_block=content)
        self.event("content_block_delta", index=0, delta=delta)
        self.event("content_block_stop", index=0)

    def do_POST(self) -> None:
        global requests
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if "count_tokens" in self.path:
            return self.refuse(404, "not_found_error", "no")
        with lock:
            requests += 1
            number = requests
        if dump := os.environ.get("FAKE_API_DUMP"):
            with open(dump, "w") as file:
                json.dump(body, file)
        if SCENARIO == "blip" and number == 3:
            return self.refuse(*ERRORS["limit"])
        if number > 3 and SCENARIO in ERRORS:
            return self.refuse(*ERRORS[SCENARIO])
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("connection", "close")
        self.end_headers()
        self.event("message_start", message={
            "id": f"msg_{number}", "type": "message", "role": "assistant", "model": body["model"], "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0}})
        if number > 3 and SCENARIO in ENDS:
            stop, text = ENDS[SCENARIO]
            self.block({"type": "text", "text": ""}, {"type": "text_delta", "text": text})
        else:
            stop = "tool_use"
            told = re.search(r"has the id (\w+)", json.dumps(body["messages"]))  # in the prompt
            asked = json.dumps({"desktop": told[1] if told else ""})
            self.block({"type": "tool_use", "id": f"toolu_{number}", "name": "mcp__desktop__see", "input": {}},
                       {"type": "input_json_delta", "partial_json": asked})
        self.event("message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 100})
        self.event("message_stop")
        self.close_connection = True


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
