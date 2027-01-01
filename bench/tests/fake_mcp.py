"""A scripted MCP server with one tool: fake_mcp.py [die | pictures]. It writes its environment to its log. With die it
ends at the second call, and with pictures each answer has three."""

import base64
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
        pictures = [{"type": "image", "mimeType": "image/png", "data": base64.b64encode(f"{calls}.{i}".encode()).decode()}
                    for i in (1, 2, 3)] if "pictures" in sys.argv else []
        result = {"content": [{"type": "text", "text": f"call {calls}"}, *pictures]}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
