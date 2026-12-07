"""Script the installed engine against the pixels and controls of a Qt editor."""

import base64
import json
import threading
import time

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from codex_app_server_smoke import call_item, message_item, tool_output

PARTS = ("Venue ", "confirmed ", "for Friday.")
EXPECTED_TEXT = "".join(PARTS)
SUCCESS = "Saved the window-scoped edit."


def capture(body, call_index, path):
    output, = [i["output"] for i in body["input"] if i.get("call_id") == f"call_desktop_{call_index}"
               and i.get("type") == "function_call_output"]
    parts = output if isinstance(output, list) else []
    encoded, = [p["image_url"] for p in parts if p["type"] == "input_image"]
    descriptor, = [json.loads(p["text"]) for p in parts if p["type"] == "input_text"]
    prefix = "data:image/png;base64,"
    if not encoded.startswith(prefix):
        raise RuntimeError("The scoped capture did not reach the model as a PNG")
    png = base64.b64decode(encoded[len(prefix):], validate=True)
    path.write_bytes(png)
    pix = GdkPixbuf.Pixbuf.new_from_file(str(path))
    w, h = pix.get_width(), pix.get_height()
    if ((descriptor.get("width"), descriptor.get("height")) != (w, h) or w < 200 or h < 140
            or not isinstance(descriptor.get("frame"), str)):
        raise RuntimeError(f"Invalid window capture {w}×{h}, metadata keys {list(descriptor)}")
    return descriptor["frame"], w, h


class VisualTurn:
    def __init__(self, directory):
        self.directory = directory
        self.ready = threading.Event()
        self.proceed = threading.Event()
        self.actions = []
        self.error = None

    def __call__(self, body):
        try:
            return self.step(body)
        except Exception as error:
            self.error = error
            raise

    def step(self, body):
        i = len(self.actions)
        if i == 0:
            wanted = {"window_capture", "window_click", "window_type", "window_press", "window_observe",
                      "window_set_text"}
            names = {t.get("name", t.get("type")) for t in body["tools"]}
            if not wanted <= names <= wanted | {"request_user_input"}:
                raise RuntimeError(f"Unexpected tools for one window: {names}")
            self.ready.set()
            if not self.proceed.wait(20):
                raise TimeoutError("The user did not start typing")
            name, args = "window_capture", {}
        elif i == 1:
            token, width, height = capture(body, 0, self.directory / "agent-before.png")
            name, args = "window_click", {"frame": token, "x": width // 2, "y": height // 2}
        elif 2 <= i < 2 + len(PARTS):
            if not tool_output(body, i - 1).get("accepted"):
                raise RuntimeError("Background click or type was refused")
            name, args = "window_type", {"text": PARTS[i - 2]}
        elif i == 2 + len(PARTS):
            if not tool_output(body, i - 1).get("accepted"):
                raise RuntimeError("Background typing was refused")
            name, args = "window_observe", {}
        elif i == 3 + len(PARTS):
            tree = tool_output(body, i - 1)
            if not any(row.get("text", "").rstrip("\n") == EXPECTED_TEXT for row in tree):
                raise RuntimeError(f"The observed editor did not contain {EXPECTED_TEXT!r}")
            button, = [row["button"] for row in tree if row.get("name") == "Save" and "button" in row]
            name, args = "window_press", {"button": button}
        elif i == 4 + len(PARTS):
            if not tool_output(body, i - 1).get("accepted"):
                raise RuntimeError("The semantic Save action failed")
            name, args = "window_capture", {}
        else:
            capture(body, i - 1, self.directory / "agent-after.png")
            return message_item(SUCCESS)
        time.sleep(.45)
        self.actions.append((time.monotonic(), name))
        return call_item(i, name, args)


def approve_qt_window(qt_pid, host, timeout=18, *, allow=True):
    from gi.repository import GLib
    from desktop_control.semantics import activate_button_element, applications_for_pid, elements

    deadline = time.monotonic() + timeout
    reports = []
    while time.monotonic() < deadline:
        if host.poll() is not None:
            raise RuntimeError(f"Window host exited before approval: {host.stderr.read()}")
        try:
            candidates = {}
            reports = []
            for app in applications_for_pid(qt_pid, timeout=.25):
                for node, _ in elements(app, limit=2200, depth_limit=36):
                    name = (node.get_name() or "").replace("&", "").strip()
                    if any(w in name.lower() for w in ("allow", "cancel", "window control")):
                        reports.append((name[:70], node.get_role_name(), node.path))
                    if name == ("Allow window control" if allow else "Cancel") and node.get_action_iface() is not None:
                        candidates[(app.app.bus_name, node.path)] = node
        except (LookupError, GLib.Error):
            candidates = {}
        if len(candidates) == 1:
            time.sleep(1.1)
            activate_button_element(next(iter(candidates.values())))
            return
        time.sleep(.08)
    raise RuntimeError(f"The target did not show a unique Qt approval button: {reports}")
