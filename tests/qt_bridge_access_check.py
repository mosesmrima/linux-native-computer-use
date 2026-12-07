"""Check the Qt bridge's app-side boundary independently of the Codex client."""

import json
import os
import socket
import struct
from pathlib import Path


def verify_unbound(pid):
    socket_path = Path(os.environ["XDG_RUNTIME_DIR"]) / f"native-window-bridge-{pid}.sock"
    requests = (
        {"op": "capture"},
        {"op": "click", "frame": "missing", "x": 0, "y": 0},
        {"op": "type", "text": "unauthorized"},
        {"op": "bind", "provider": "org.freedesktop.DBus", "path": "/not/a/window"},
    )
    for request in requests:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(str(socket_path))
            owner_pid, owner_uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if (owner_pid, owner_uid) != (pid, os.getuid()):
                raise RuntimeError("The test socket is outside the expected test process")
            with client.makefile("rwb", buffering=0) as io:
                io.write(json.dumps(request).encode() + b"\n")
                reply = json.loads(io.readline(4096))
                if reply.get("ok") is not False or "png" in reply or io.readline(1):
                    raise RuntimeError(f"The unapproved {request['op']} operation was not refused and closed")
    print("PASS: the Qt application refused unbound capture, pointer, text and an invalid window identity", flush=True)
