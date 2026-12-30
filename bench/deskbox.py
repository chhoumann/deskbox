"""deskbox as its users have it: its command line and its MCP server. Both are the same for every version that the suite
knows, so nothing here asks which one it is."""

import contextlib
import json
import subprocess
import threading
from typing import IO, Any


class Problem(Exception):
    """What deskbox said instead of doing what it was asked."""


def run(program: list[str], command: str, *words: str) -> str:
    """One command of the shell, and what it prints."""
    done = subprocess.run([*program, command, *words], capture_output=True)
    if done.returncode:
        raise Problem(done.stderr.decode(errors="replace").strip() or f"{command} ended with {done.returncode}")
    return done.stdout.decode()


class Server:
    """An MCP server on stdio. It ends when this process ends, however it does, and with it the desktops it started.
    Ctrl+C in a terminal goes to all programs there, and a docker run that is interrupted while it starts leaves its
    container behind. So the server has a session of its own."""

    def __init__(self, command: list[str], environment: dict[str, str] | None = None,
                 errors: IO[bytes] | int | None = None) -> None:
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                        env=environment, start_new_session=True)
        self.waiting: dict[int, dict[str, Any]] = {}
        self.arrived = threading.Condition()
        self.next = 0
        threading.Thread(target=self.read, daemon=True).start()
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "bench", "version": "1"}})
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def write(self, message: dict[str, Any]) -> None:
        assert self.process.stdin
        with contextlib.suppress(BrokenPipeError):  # it has ended, and ask() says so
            self.process.stdin.write(json.dumps(message).encode() + b"\n")
            self.process.stdin.flush()

    def read(self) -> None:
        assert self.process.stdout
        try:
            with self.process.stdout as lines:
                for line in lines:
                    message = json.loads(line)
                    if "id" in message and "method" not in message:
                        with self.arrived:
                            self.waiting[message["id"]] = message
                            self.arrived.notify_all()
        finally:  # also after a line that is no JSON
            with self.arrived:
                self.next = -1
                self.arrived.notify_all()

    def ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        ended = {"error": {"code": -32000, "message": "The MCP server has ended"}}
        with self.arrived:
            if self.next < 0:
                return ended
            self.next += 1
            request = self.next
            self.write({"jsonrpc": "2.0", "id": request, "method": method, "params": params})
            self.arrived.wait_for(lambda: request in self.waiting or self.next < 0)
            return self.waiting.pop(request, ended)

    def call(self, tool: str, **arguments: Any) -> str:
        """What a tool says."""
        reply = self.ask("tools/call", {"name": tool, "arguments": arguments})
        result = reply.get("result") or {"isError": True, "content": [{"type": "text", "text": str(reply["error"])}]}
        text = "\n".join(part["text"] for part in result["content"] if part["type"] == "text")
        if result.get("isError"):
            raise Problem(text)
        return text

    def close(self) -> None:
        """Ends the server. read() empties its output meanwhile."""
        assert self.process.stdin
        with contextlib.suppress(BrokenPipeError):  # if something is left that it never read
            self.process.stdin.close()
        self.process.wait()
