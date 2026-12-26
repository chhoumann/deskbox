"""Runs in a container of its own, as root: connects a viewer to the bridge and then cuts the network under it."""
import asyncio
import fcntl
import importlib.machinery
import importlib.util
import os
import socket
import struct
import threading
import time
from pathlib import Path

loader = importlib.machinery.SourceFileLoader("deskbox", "/deskbox")
deskbox = importlib.util.module_from_spec(importlib.util.spec_from_loader("deskbox", loader))
loader.exec_module(deskbox)
deskbox.VIEWER_LOST_SECONDS = 6

# Stands in for docker: "exec" is the connection into the desktop, open for as long as somebody watches.
Path("/tmp/docker").write_text("""#!/bin/sh
[ $1 = wait ] && exec sleep 100
touch /tmp/watching; cat; rm /tmp/watching
""")
os.chmod("/tmp/docker", 0o755)
os.environ["PATH"] = "/tmp:" + os.environ["PATH"]

ports: list[int] = []
deskbox.print = lambda port, **_: ports.append(port)
threading.Thread(target=lambda: asyncio.run(deskbox.bridge("x", "127.0.0.1", 0)), daemon=True).start()
while not ports:
    time.sleep(0.05)
viewer = socket.create_connection(("127.0.0.1", ports[0]))
while not os.path.exists("/tmp/watching"):
    time.sleep(0.05)
viewer.sendall(b"hello")
viewer.recv(5)

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
    fcntl.ioctl(control, 0x8914, struct.pack("16sH14x", b"lo", 0))  # SIOCSIFFLAGS: take the interface down
deadline = time.monotonic() + 20
while os.path.exists("/tmp/watching") and time.monotonic() < deadline:
    time.sleep(0.2)
print("still counted as watching" if os.path.exists("/tmp/watching") else "let go", flush=True)
os._exit(0)
