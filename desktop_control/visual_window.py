"""Client for the opt-in Qt Widgets window bridge. Input never targets a seat."""

import base64
import binascii
import json
import os
import select
import socket
import struct
import time
from pathlib import Path


MAX_REPLY = 24 * 1024 * 1024



def _readable(sock, timeout):
    """Return whether ``sock`` is readable; poll() has no FD_SETSIZE limit unlike select()."""
    poller = select.poll()
    poller.register(sock, select.POLLIN | select.POLLHUP | select.POLLERR)
    return bool(poller.poll(int(timeout * 1000)))

def bridge_path(pid):
    return Path(os.environ["XDG_RUNTIME_DIR"]) / f"native-window-bridge-{pid}.sock"


class VisualWindow:
    def __init__(self, pid, ref, gate):
        self.gate = gate
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.frame = None
        self.clicked = False
        try:
            self.sock.settimeout(1)
            self.sock.connect(str(bridge_path(pid)))
            peer = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            peer_pid, peer_uid, _ = struct.unpack("3i", peer)
            if peer_pid != pid or peer_uid != os.getuid():
                raise PermissionError("The visual bridge does not belong to the selected process")
            self._request("bind", timeout=120, provider=ref.provider, path=ref.path)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.invalidate()
        self.sock.close()

    def invalidate(self):
        self.frame = None
        self.clicked = False

    def require_open(self):
        self.gate.require_open()
        if self.sock.fileno() < 0 or _readable(self.sock, 0):
            # Replies are synchronous. Outside a request readability means closure
            # or unsolicited data, either of which ends the entire window grant.
            self.close()
            raise PermissionError("The selected window ended its visual grant")

    def _request(self, op, *, timeout=8, **args):
        self.require_open()
        try:
            self.sock.sendall(json.dumps({"op": op, **args}, ensure_ascii=False).encode() + b"\n")
            data = bytearray()
            deadline = time.monotonic() + timeout
            while True:
                self.gate.require_open()
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the approved window")
                if not _readable(self.sock, 0.08):
                    continue
                part = self.sock.recv(65536)
                if not part:
                    raise PermissionError("The window closed its bridge connection")
                data.extend(part)
                if len(data) > MAX_REPLY:
                    raise ValueError("The window returned an oversized reply")
                if b"\n" in part:
                    if not data.endswith(b"\n") or data.count(b"\n") != 1:
                        raise ValueError("Unexpected window bridge response")
                    break
            result = json.loads(data)
            if not isinstance(result, dict) or type(result.get("ok")) is not bool:
                raise ValueError("Malformed window bridge response")
            self.gate.require_open()
        except BaseException:
            self.close()
            raise
        if not result["ok"]:
            self.invalidate()
            raise RuntimeError(str(result.get("error", "Window refused this operation"))[:300])
        return result

    def capture(self):
        self.frame = None
        reply = self._request("capture")
        width, height, frame = (reply.get(k) for k in ("width", "height", "frame"))
        if (not isinstance(frame, str) or not 1 <= len(frame) <= 128
                or any(type(d) is not int or not 0 < d <= 16384 for d in (width, height))
                or width * height > 32 * 1024 * 1024):
            raise ValueError("Invalid window frame geometry or token")
        try:
            png = base64.b64decode(reply["png"], validate=True)
        except (KeyError, TypeError, binascii.Error) as error:
            raise ValueError("Invalid window PNG encoding") from error
        if (len(png) < 33 or png[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or struct.unpack(">II", png[16:24]) != (width, height)):
            raise ValueError("The captured image disagrees with the window coordinate space")
        self.frame = (frame, width, height)
        return [{"type": "inputText", "text": json.dumps({"frame": frame, "width": width, "height": height})},
                {"type": "inputImage", "imageUrl": "data:image/png;base64," + reply["png"]}]

    def click(self, frame, x, y):
        saved = self.frame
        self.invalidate()
        if (saved is None or frame != saved[0] or type(x) is not int or type(y) is not int
                or not 0 <= x < saved[1] or not 0 <= y < saved[2]):
            raise ValueError("Click requires a point inside the latest unused window frame")
        self._request("click", frame=frame, x=x, y=y)
        self.clicked = True

    def type_text(self, text):
        if not self.clicked:
            raise ValueError("Click the text recipient in the approved window first")
        if not isinstance(text, str) or not text or len(text) > 8192 or "\x00" in text:
            raise ValueError("Supply 1 to 8192 characters of text without NUL")
        self.frame = None
        self._request("type", text=text)
