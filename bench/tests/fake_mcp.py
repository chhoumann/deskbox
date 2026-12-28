"""A scripted MCP server with one tool: fake_mcp.py [die]. It writes its environment to its log, and with die it ends at
the second call."""

import json
import os
import sys

print(json.dumps(dict(os.environ)), file=sys.stderr, flush=True)
calls = 0
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    result: dict[str, object] = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                 "serverInfo": {"name": "fake", "version": "1"}}
    if message["method"] == "tools/list":
        see = {"name": "see", "description": "see",
               "inputSchema": {"type": "object", "properties": {"desktop": {"type": "string"}}}}
        result = {"tools": [see]}
    elif message["method"] == "tools/call":
        calls += 1
        if calls == 2 and "die" in sys.argv:
            sys.exit(1)
        result = {"content": [{"type": "text", "text": f"call {calls}"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
