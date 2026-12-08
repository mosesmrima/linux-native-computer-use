"""Sky's packaged Linux JSON transport, scoped to one compositor-selected window."""
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import tempfile

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from .compositor_trial import WindowGrant


class SkyWindowServer:
    def __init__(self, grant, directory, max_frames):
        self.grant = grant
        self.max_frames = max_frames
        self.directory = Path(directory)
        self.window_id = secrets.randbelow(2**52) + 1
        self.files = []
        self.frame = None
        self.ended = False

    def discard(self):
        self.ended = True
        self.frame = None
        for file in self.files:
            file.unlink(missing_ok=True)
        self.files.clear()

    def stop(self):
        try:
            self.grant.stop()
        finally:
            self.discard()

    def poll(self):
        if not self.ended:
            try:
                if self.grant.call("State") == ("approved",):
                    return GLib.SOURCE_CONTINUE
            except (GLib.Error, OSError):
                pass
            self.discard()
        return GLib.SOURCE_CONTINUE

    def screenshot(self):
        self.frame = None
        meta, image = self.grant.dispatch("window_capture", {})
        info = json.loads(meta["text"])
        png = base64.b64decode(image["imageUrl"].split(",", 1)[1], validate=True)
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(png))
        pixels = GdkPixbuf.Pixbuf.new_from_stream(stream)
        ok, jpeg = pixels.save_to_bufferv("jpeg", ["quality"], ["94"])
        if not ok:
            raise ValueError("JPEG conversion failed")
        with tempfile.NamedTemporaryFile(dir=self.directory, suffix=".jpg", delete=False) as output:
            self.files.append(Path(output.name))
            output.write(jpeg)
        if len(self.files) > self.max_frames:
            self.files.pop(0).unlink(missing_ok=True)
        try:
            self.grant.require_open()
        except (GLib.Error, OSError):
            self.discard()
            raise
        self.frame = info["frame"]
        return [{"filepath": output.name}]

    def dispatch(self, command, args):
        if self.ended:
            raise PermissionError("The compositor ended the window grant")
        self.grant.require_open()
        if not isinstance(args, dict):
            raise ValueError("Supply a Sky input object")
        if command == "get_screenshot" and not args:
            return self.screenshot()
        if command == "list_windows" and not args:
            if "WindowSize" in self.grant.methods:
                size, = self.grant.call("WindowSize")
                if len(size) != 2 or not all(type(n) is int and 0 < n <= 16384 for n in size):
                    raise RuntimeError("The selected surface has no current logical dimensions")
                width, height = size
            else:
                if self.grant.image_size is None:
                    self.grant.dispatch("window_capture", {})
                    self.grant.observation = None
                width, height = self.grant.image_size
            return [{"id": self.window_id, "app": "Approved window", "x": 0, "y": 0,
                     "width": width, "height": height, "focused": False, "modal": False}]
        keys = {"click": {"window", "x", "y"}, "type_text": {"window", "text"},
                "press_key": {"window", "key"}}
        if command not in keys or set(args) != keys[command]:
            raise ValueError("Unsupported operation or arguments for the approved window")
        window = args["window"]
        if not isinstance(window, dict) or type(window.get("id")) is not int or window["id"] != self.window_id:
            raise PermissionError("Supply the window handle returned by this grant")
        if command == "click":
            token, self.frame = self.frame, None
            if token is None:
                raise ValueError("Take a fresh screenshot before clicking")
            self.grant.dispatch("window_click", {"frame": token, "x": args["x"], "y": args["y"]})
        elif command == "type_text":
            self.grant.dispatch("window_type", {"text": args["text"]})
        else:
            self.grant.dispatch("window_key", {"chord": args["key"]})


@contextmanager
def window_server(directory, max_frames):
    grant = WindowGrant()
    try:
        grant.request()
        grant.tools()
        server = SkyWindowServer(grant, directory, max_frames)
        timer = GLib.timeout_add(250, server.poll)
        try:
            yield server
        finally:
            GLib.source_remove(timer)
            server.discard()
    finally:
        try:
            if not grant.bus.is_closed():
                grant.call("Stop")
        except GLib.Error:
            pass  # The compositor already ended the grant; keep the original error, if any.
        finally:
            grant.close_semantics()
            if not grant.bus.is_closed():
                grant.bus.close_sync(None)
