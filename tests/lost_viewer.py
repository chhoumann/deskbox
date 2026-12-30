"""Runs in a container of its own, as root: connects two viewers to the bridge of `deskbox view` and then cuts the
network under them. Prints how many seconds each of them still counted as watching."""
import fcntl
import json
import os
import socket
import struct
import subprocess
import time
from pathlib import Path

# Stands in for docker: "exec" is the connection into the desktop, open for as long as somebody watches. On that of the
# busy viewer the screen changes all the time.
Path("/tmp/docker").write_text("""#!/bin/sh
[ $1 = wait ] && exec sleep 1000
read -r viewer
[ $viewer = busy ] && while sleep 1; do echo changed; done &
touch /tmp/$viewer; echo; cat; rm /tmp/$viewer
""")
os.chmod("/tmp/docker", 0o755)
bridge = subprocess.Popen(["/deskbox", "bridge", "x", "127.0.0.1", "0"], stdout=subprocess.PIPE,
                          env={"PATH": f"/tmp:{os.environ['PATH']}"})
port = int(bridge.stdout.readline())
watching = {}
for viewer in ("silent", "busy"):
    watching[viewer] = socket.create_connection(("127.0.0.1", port))
    watching[viewer].sendall(f"{viewer}\n".encode())
    watching[viewer].recv(1)

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
    fcntl.ioctl(control, 0x8914, struct.pack("16sH14x", b"lo", 0))  # SIOCSIFFLAGS: take the interface down
cut, counted = time.monotonic(), {}
while len(counted) < len(watching) and time.monotonic() - cut < 200:
    for viewer in watching:
        if viewer not in counted and not os.path.exists(f"/tmp/{viewer}"):
            counted[viewer] = round(time.monotonic() - cut)
    time.sleep(0.2)
print(json.dumps({viewer: counted.get(viewer, "over 200") for viewer in watching}), flush=True)
os._exit(0)
