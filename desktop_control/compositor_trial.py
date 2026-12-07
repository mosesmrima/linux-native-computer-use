"""Run a Codex turn using the operations authorized by the compositor window picker."""
import argparse
import base64
import hashlib
import json
import logging
import os
import struct
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from gi.repository import Gio, GLib

from .codex import AppServer, ToolError, function
from .window_access import WindowStopEndpoint


log = logging.getLogger(__name__)


def unpack_capture(reply):
    fields = reply.get_child_value(0)
    if not fields.n_children():
        return ({},)
    frame = fields.lookup_value("frame", GLib.VariantType.new("s"))
    png = fields.lookup_value("png", GLib.VariantType.new("ay"))
    width = fields.lookup_value("width", None)
    height = fields.lookup_value("height", None)
    if (frame is None or png is None or width is None or height is None or
            width.get_type_string() not in ("u", "i") or height.get_type_string() not in ("u", "i")):
        raise ToolError("Invalid compositor capture fields")
    # Recursive unpack() visits each PNG byte as a separate GVariant in Python.
    result = {"frame": frame.get_string(), "width": width.unpack(), "height": height.unpack(),
              "png": png.get_data_as_bytes().get_data()}
    client = fields.lookup_value("client", None)
    if client is not None and client.get_type_string() in {"(iiii)", "av"}:
        rect = client.unpack()
        if len(rect) == 4 and all(type(n) is int for n in rect):
            result["client"] = tuple(rect)
    return (result,)


KEY_CHORDS = ("Return", "BackSpace", "Tab", "Escape", "Left", "Right", "Up", "Down", "Home", "End",
              "Delete", "Ctrl+a", "Ctrl+z", "Shift+Left", "Shift+Right")


class WindowGrant:
    def __init__(self):
        self.observation = None
        self.image_size = None
        self.client_rect = None
        self.clicked = False
        self.methods = set()
        self.scope = None
        self.action_names = set()
        backends = {"KDE": ("org.kde.KWin", "org.example.KWin.WindowControlTrial"),
                    "GNOME": ("org.gnome.Shell", "org.example.Mutter.WindowControlTrial")}
        desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")
        backend = next((backends[name] for name in desktops if name in backends), None)
        if backend is None:
            raise RuntimeError("A supported compositor trial is required")
        service, self.interface = backend
        # Each grant must have a different D-Bus identity even when the same
        # process hosts several turns.
        address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION)
        self.bus = Gio.DBusConnection.new_for_address_sync(
            address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.bus.set_exit_on_close(False)
        try:
            self.owner, = self.bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "GetNameOwner", GLib.Variant("(s)", (service,)), None, 0, 2000, None
            ).unpack()
        except BaseException:
            self.bus.close_sync(None)
            raise

    def stop(self):
        self.observation = None
        self.clicked = False
        self.call("Stop")
        self.close_semantics()
        if self.call("State") != ("closed",):
            raise RuntimeError("The compositor has not confirmed that window access ended")

    def call(self, method, signature=None, args=()):
        params = GLib.Variant(signature, args) if signature else None
        started = time.monotonic()
        reply = self.bus.call_sync(
            self.owner, "/WindowControlTrial", self.interface,
            method, params, None, Gio.DBusCallFlags.NO_AUTO_START, 4000, None
        )
        result = unpack_capture(reply) if method == "Capture" else reply.unpack()
        if method in ("Click", "Type", "Key", "Capture", "Scroll", "Drag", "ActivateWindowAction"):
            # Keep diagnostic output free of window pixels, coordinates and text.
            log.debug("%s %s (%.1f ms)", method, "accepted" if result and result[0] else "refused",
                      (time.monotonic() - started) * 1000)
        return result

    def require_open(self):
        context = GLib.MainContext.default()
        for _ in range(32):
            if not context.iteration(False):
                break
        if self.call("State") != ("approved",):
            raise PermissionError("The compositor ended the window grant")

    def request(self):
        try:
            accepted, = self.call("Request")
        except GLib.Error as error:
            if Gio.DBusError.get_remote_error(error) in {
                "org.freedesktop.DBus.Error.UnknownMethod",
                "org.freedesktop.DBus.Error.UnknownObject",
                "org.freedesktop.DBus.Error.UnknownInterface",
            }:
                raise RuntimeError("This compositor has no window-control trial installed") from error
            raise
        if not accepted:
            raise PermissionError("The compositor could not open a new window grant")
        deadline = time.monotonic() + 90
        while self.call("State") == ("pending",):
            if time.monotonic() >= deadline:
                raise TimeoutError("The window selection timed out")
            time.sleep(.15)
        self.require_open()

    def close_semantics(self):
        self.action_names.clear()
        if self.scope:
            self.scope.close()
            self.scope = None

    def tools(self):
        xml, = self.bus.call_sync(
            self.owner, "/WindowControlTrial", "org.freedesktop.DBus.Introspectable",
            "Introspect", None, GLib.VariantType.new("(s)"), Gio.DBusCallFlags.NO_AUTO_START,
            4000, None).unpack()
        node = Gio.DBusNodeInfo.new_for_xml(xml)
        interface = node.lookup_interface(self.interface)
        if interface is None:
            raise RuntimeError("The compositor window interface disappeared")
        self.methods = {method.name for method in interface.methods}
        coordinates = {"x": {"type": "integer"}, "y": {"type": "integer"}, "frame": {"type": "string"}}
        tools = [
            function("window_capture", "See the selected window and obtain its frame token."),
            function("window_click", "Click a logical pixel on the most recent frame.", coordinates),
            function("window_type", ("Type up to 256 printable characters at the last accepted click." if "UnicodeType" in self.methods else
                                     "Type up to 256 printable ASCII characters at the last accepted click."),
                     {"text": {"type": "string"}}),
        ]
        if "Drag" in self.methods:
            tools.append(function("window_drag", "Drag within the approved window on the latest frame.",
                                  {**coordinates, "end_x": {"type": "integer"}, "end_y": {"type": "integer"}}))
        if "Key" in self.methods:
            tools.append(function("window_key", "Send an editing or navigation key after a successful window click.",
                                  {"chord": {"type": "string", "enum": list(KEY_CHORDS)}}))
        if "Scroll" in self.methods:
            delta = {"type": "integer", "minimum": -10, "maximum": 10}
            tools.append(function("window_scroll", "Scroll at the indicated pixel by wheel notches. Positive is right/down.",
                                  {**coordinates, "dx": delta, "dy": delta}))
        if {"WindowActions", "ActivateWindowAction", "SemanticTarget"} <= self.methods and all(self.call("SemanticTarget")):
            tools.extend([function("window_actions", "List enabled parameterless actions exported by the approved window."),
                          function("window_action", "Invoke an action returned by window_actions.",
                                   {"name": {"type": "string"}})])
        if "AccessibleTarget" in self.methods:
            identity = self.call("AccessibleTarget")
            if len(identity) == 2 and all(identity):
                from .compositor_semantics import bound_window
                try:
                    self.scope = bound_window(self, tuple(identity))
                except (GLib.Error, LookupError, OSError, ValueError) as exc:
                    log.info("Accessibility is unavailable for this window (%s)", type(exc).__name__)
                if self.scope:
                    tools.extend([function("window_tree", "Read the accessible controls of the approved window."),
                                  function("window_click_button", "Click an observed button using the current screenshot.",
                                           {"button": {"type": "string"}, "frame": {"type": "string"}})])
        return tools

    def click_observation(self, token, x, y):
        observed = self.observation
        self.observation = None
        self.clicked = False
        if not observed or token != observed[0]:
            return False
        if self.call("Click", "(sii)", (token, x, y)) == (True,):
            return True
        # A caret can blink between observation and click. Only retry on a
        # newly issued token for a byte-identical image of the same grant.
        deadline = time.monotonic() + 1.25
        for _ in range(6):
            self.require_open()
            if time.monotonic() >= deadline:
                break
            current, = self.call("Capture")
            if not current:
                break
            if hashlib.sha256(current["png"]).digest() == observed[1]:
                return self.call("Click", "(sii)", (current["frame"], x, y)) == (True,)
            time.sleep(.13)
        return False

    def inside(self, x, y):
        return (type(x) is int and type(y) is int and self.image_size is not None
                and 0 <= x < self.image_size[0] and 0 <= y < self.image_size[1])

    def consume_frame(self, args):
        observed, self.observation = self.observation, None
        self.clicked = False
        if not observed or args["frame"] != observed[0] or not self.inside(args["x"], args["y"]):
            raise ToolError("Use a fresh frame and an in-window position")

    def dispatch(self, name, args):
        self.require_open()
        if not isinstance(args, dict):
            raise ToolError("Supply a window operation")
        if name == "window_capture" and not args:
            self.observation = None
            result, = self.call("Capture")
            if not result:
                raise ToolError("The compositor could not read the selected surface's pixels")
            png = bytes(result["png"])
            width, height = result["width"], result["height"]
            if (len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or
                    struct.unpack(">II", png[16:24]) != (width, height)):
                raise ToolError("Invalid compositor PNG")
            self.image_size = (width, height)
            self.client_rect = result.get("client")
            self.observation = (result["frame"], hashlib.sha256(png).digest())
            out = [{"type": "inputText", "text": json.dumps(
                {"width": width, "height": height, "frame": result["frame"]})},
                {"type": "inputImage", "imageUrl": "data:image/png;base64," + base64.b64encode(png).decode()}]
        elif (name == "window_click" and set(args) == {"frame", "x", "y"}
              and isinstance(args["frame"], str) and all(type(args[k]) is int and 0 <= args[k] <= 16384 for k in ("x", "y"))):
            self.clicked = self.click_observation(args["frame"], args["x"], args["y"])
            if not self.clicked:
                raise ToolError("The frame changed or this surface cannot accept an independent click")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif name == "window_drag" and "Drag" in self.methods and set(args) == {"frame", "x", "y", "end_x", "end_y"}:
            self.consume_frame(args)
            if not self.inside(args["end_x"], args["end_y"]):
                raise ToolError("The drag endpoint must be inside the approved window")
            if self.call("Drag", "(siiii)", tuple(args[k] for k in ("frame", "x", "y", "end_x", "end_y"))) != (True,):
                raise ToolError("The compositor refused the drag on this frame")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif name == "window_scroll" and "Scroll" in self.methods and set(args) == {"frame", "x", "y", "dx", "dy"}:
            self.consume_frame(args)
            if (not all(type(args[k]) is int for k in ("dx", "dy")) or
                    max(abs(args["dx"]), abs(args["dy"])) not in range(1, 11)):
                raise ToolError("Use 1–10 wheel notches")
            if self.call("Scroll", "(siidd)", tuple(args[k] for k in ("frame", "x", "y", "dx", "dy"))) != (True,):
                raise ToolError("The compositor refused the scroll on this frame")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif name == "window_actions" and not args and "WindowActions" in self.methods:
            names, = self.call("WindowActions")
            self.action_names = set(names)
            out = [{"type": "inputText", "text": json.dumps(sorted(self.action_names))}]
        elif name == "window_action" and set(args) == {"name"} and isinstance(args["name"], str):
            allowed, self.action_names = self.action_names, set()
            if args["name"] not in allowed or self.call("ActivateWindowAction", "(s)", (args["name"],)) != (True,):
                raise ToolError("The selected window action is unavailable")
            self.clicked = False
            self.observation = None
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif name == "window_tree" and not args and self.scope:
            try:
                tree = self.scope.observe()
            except (GLib.Error, LookupError, RuntimeError) as exc:
                raise ToolError("Could not read the selected accessibility tree") from exc
            # Writes are routed by the compositor. Only verified buttons get an action handle.
            rows = [{k: v for k, v in row.items() if k in ("name", "role", "depth", "button", "text")}
                    for row in tree]
            out = [{"type": "inputText", "text": json.dumps(rows, ensure_ascii=False)}]
        elif name == "window_key" and "Key" in self.methods and set(args) == {"chord"}:
            if not self.clicked or args["chord"] not in KEY_CHORDS:
                raise ToolError("Click the approved window first and supply a supported key")
            self.observation = None
            if self.call("Key", "(s)", (args["chord"],)) != (True,):
                raise ToolError("The selected window refused the key")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif (name == "window_click_button" and self.scope and set(args) == {"frame", "button"}
              and isinstance(args["button"], str)):
            from .compositor_semantics import button_point
            self.clicked = False
            if not self.observation or args["frame"] != self.observation[0]:
                raise ToolError("Use the latest approved window frame")
            try:
                x, y = button_point(self.scope, args["button"], self.image_size, self.client_rect)
            except (GLib.Error, LookupError) as exc:
                raise ToolError("The button no longer has a verified position in this window") from exc
            self.clicked = self.click_observation(args["frame"], x, y)
            if not self.clicked:
                raise ToolError("The selected button changed before the compositor could click it")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        elif name == "window_type" and set(args) == {"text"} and isinstance(args["text"], str):
            value = args["text"]
            method = "Type" if value.isascii() else "UnicodeType"
            if not 1 <= len(value) <= 256 or not value.isprintable() or (method == "UnicodeType" and method not in self.methods):
                raise ToolError("Enter 1 to 256 printable characters supported by this window backend")
            if any(ord(ch) > 0xffff for ch in value):
                if not self.scope or (self.scope.app.get_toolkit_name() or "").casefold() != "gtk":
                    raise ToolError("This window cannot confirm supplementary Unicode input. The text was withheld.")
                self.scope._check_open()
            if not self.clicked:
                raise ToolError("A successful click on the selected window is required before typing")
            if self.call(method, "(s)", (value,)) != (True,):
                raise ToolError("The selected surface refused the text")
            out = [{"type": "inputText", "text": '{"dispatched":true}'}]
        else:
            raise ToolError("Unknown window operation or invalid arguments")
        self.require_open()
        return out


def run(prompt, codex, timeout=160):
    if timeout <= 0:
        raise ValueError("Turn timeout must be positive")
    grant = WindowGrant()
    try:
        grant.request()
        tools = grant.tools()
        with WindowStopEndpoint(grant.bus, grant.stop), TemporaryDirectory(prefix="compositor-codex-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            with AppServer(codex, root, window_only=True, check_session=grant.require_open) as engine:
                return engine.run_turn(workspace, prompt, tools, grant.dispatch, timeout=timeout, desktop_only=True)
    finally:
        # The picker may have gone away with the compositor during the turn.
        try:
            grant.call("Stop")
        except GLib.Error:
            pass
        finally:
            grant.close_semantics()
            if not grant.bus.is_closed():
                grant.bus.close_sync(None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--codex", default="/usr/lib/chatgpt/resources/codex")
    parser.add_argument("--trace-actions", action="store_true",
                        help="Log timestamps and compositor operation outcomes to stderr")
    options = parser.parse_args()
    if options.trace_actions:
        logging.basicConfig(format="%(asctime)s %(message)s", level=logging.DEBUG)
    print(json.dumps(run(options.prompt, options.codex)))
