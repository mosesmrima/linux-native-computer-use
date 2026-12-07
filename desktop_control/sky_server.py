"""Opt-in Wayland backend for the packaged Sky Linux desktop transport."""

import argparse
import collections
import json
import math
import os
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib

from .capture import session_capture
from .grant import grant_directory, retained_session, session_lock
from .portal import DesktopPortal, MONITOR, PortalError
from .seat_input import input_for

BTN = {"left": 0x110, "right": 0x111, "middle": 0x112}
MODIFIER = {"Ctrl": "Control_L", "Control": "Control_L", "Shift": "Shift_L", "Alt": "Alt_L", "Super": "Super_L"}
# Linux input-event-codes.h. A modifier must stay physically down across pointer events.
MODIFIER_CODES = {Gdk.KEY_Shift_L: 42, Gdk.KEY_Shift_R: 54, Gdk.KEY_Control_L: 29,
                  Gdk.KEY_Control_R: 97, Gdk.KEY_Alt_L: 56, Gdk.KEY_Alt_R: 100,
                  Gdk.KEY_Super_L: 125, Gdk.KEY_Super_R: 126}
MAX_CACHED_FRAMES = 16


class SkyTransport:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        # Requests arrive from a GLib source that can fire again while a request pumps the
        # same main context (input holds, portal waits). Queue them so replies stay ordered.
        self.queued = collections.deque()
        self.busy = False

    def _submit(self, line):
        self.queued.append(line)
        if self.busy:
            return
        self.busy = True
        try:
            while self.queued:
                self._reply(self.queued.popleft())
        finally:
            self.busy = False

    def _reply(self, line):
        request_id = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            if type(request_id) is not int:
                raise ValueError("Request must have a numeric ID")
            result = self.dispatch(request["command"], request.get("input", {}))
            reply = {"id": request_id, "ok": True, "output": result}
        except (GLib.Error, ValueError, TypeError, AttributeError, LookupError, OSError, RuntimeError) as error:
            reply = {"id": request_id, "ok": False, "error": str(error)}
        except Exception as error:  # noqa: BLE001 - always answer so the client never hangs
            print(f"Unexpected Sky request failure: {error!r}", file=sys.stderr, flush=True)
            reply = {"id": request_id, "ok": False, "error": "Internal error handling the request"}
        print(json.dumps(reply), flush=True)

    def run(self):
        # Keep the session bus dispatching even when the host sends no requests.
        loop = GLib.MainLoop()
        fd = sys.stdin.fileno()
        pending = bytearray()

        def read_input(_fd, condition):
            data = os.read(fd, 65536)
            if data:
                pending.extend(data)
                while (end := pending.find(b"\n")) >= 0:
                    line = bytes(pending[:end])
                    del pending[:end + 1]
                    self._submit(line)
                return GLib.SOURCE_CONTINUE
            if pending:
                self._submit(bytes(pending))
            loop.quit()
            return GLib.SOURCE_CONTINUE

        source = GLib.unix_fd_add_full(GLib.PRIORITY_DEFAULT, fd,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, read_input)
        try:
            loop.run()
        finally:
            GLib.source_remove(source)


class SkyWaylandServer:
    def __init__(self, session, temp_directory, resources):
        self.session = session
        self.directory = Path(temp_directory)
        self.frames = []
        self.image_size = None
        self.stream = session.require_stream(source_type=MONITOR)
        if session.grant.get("devices", 0) & 3 != 3:
            raise PortalError("The desktop must grant keyboard and pointer access")
        self.input = input_for(session, self.stream, os.environ.get("DESKTOP_CONTROL_SKY_INPUT", "auto"))
        self.resources = resources
        self.capture = None
        session.on_close(self._discard_frames)

    def _discard_frames(self):
        self.image_size = None
        for path in self.frames:
            path.unlink(missing_ok=True)
        self.frames.clear()

    def screenshot(self):
        self.session._require_open()
        if self.capture is None:
            self.capture = self.resources.enter_context(
                session_capture(self.session, self.stream, encoding="jpeg", continuous=True))
        data, self.image_size = self.capture.grab(fresh=self.image_size is not None)
        self.session._require_open()
        number = len(self.frames)
        while (self.directory / f"frame-{number}.jpg").exists():
            number += 1
        dest = self.directory / f"frame-{number}.jpg"
        with dest.open("xb") as frame:
            frame.write(data)
        self.frames.append(dest)
        if len(self.frames) > MAX_CACHED_FRAMES:
            self.frames.pop(0).unlink()
        return [{"filepath": str(dest)}]

    def position(self, args):
        if not isinstance(args, dict):
            raise ValueError("Each position needs x and y coordinates")
        x, y = args.get("x"), args.get("y")
        if not self.image_size:
            raise PortalError("Take a screenshot before supplying capture-pixel coordinates")
        if not all((type(coord) is int or type(coord) is float and math.isfinite(coord)) for coord in (x, y)):
            raise ValueError("Supply finite x and y coordinates")
        width, height = self.image_size
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("Coordinates lie outside the granted monitor frame")
        return x / width, y / height

    def move_to(self, position):
        self.input.move(*position)

    def move(self, args):
        pos = self.position(args)
        with self.held_keys(args.get("key")):
            self.move_to(pos)

    @contextmanager
    def button_down(self, button):
        self.input.button(button, 1)
        try:
            yield
        finally:
            self.input.button(button, 0)

    def drag(self, args):
        path = args.get("path")
        if not isinstance(path, list) or not 2 <= len(path) <= 256:
            raise ValueError("A drag path must contain 2 to 256 points")
        # Validate the entire path before the first input reaches the desktop.
        positions = [self.position(point) for point in path]
        with self.held_keys(args.get("key")):
            self.move_to(positions[0])
            with self.button_down(BTN["left"]):
                for position in positions[1:]:
                    self.session.wait(0.032)
                    self.move_to(position)

    def scroll(self, args):
        if args.get("element_id") is not None:
            raise PortalError("Element scrolling requires window scope")
        direction = args.get("direction")
        axes = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
        aliases = {"u": "up", "d": "down", "l": "left", "r": "right"}
        axis = axes.get(aliases.get(direction, direction))
        if axis is None:
            raise ValueError("Select a scroll direction")
        pixels = args.get("pixels", 120)
        if type(pixels) not in (int, float) or not 0 < pixels <= 10000:
            raise ValueError("Scroll distance must be positive and at most 10000 pixels")
        pos = self.position(args) if "x" in args or "y" in args else None
        with self.held_keys(args.get("key")):
            if pos is not None:
                self.move_to(pos)
            self.input.scroll(axis[0] * pixels, axis[1] * pixels)

    def click(self, args):
        if args.get("element_id") is not None:
            raise PortalError("Element clicks require window scope")
        count = args.get("click_count", 1)
        if type(count) is not int or not 1 <= count <= 3:
            raise ValueError("Supply a click count between 1 and 3")
        duration = self.duration(args)
        button = BTN[args.get("mouse_button", "left")]
        pos = self.position(args) if "x" in args or "y" in args else None
        with self.held_keys(args.get("key")):
            if pos is not None:
                self.move_to(pos)
            for index in range(count):
                if index:
                    self.session.wait(0.05)
                with self.button_down(button):
                    self.session.wait(duration)

    @staticmethod
    def duration(args):
        duration = args.get("duration", 0)
        if type(duration) not in (int, float) or not 0 <= duration <= 2500:
            raise ValueError("Hold duration must be between 0 and 2500 ms")
        return duration / 1000

    @contextmanager
    def held_keys(self, chord):
        if chord is None:
            yield
            return
        if not isinstance(chord, str) or not chord or len(chord) > 80:
            raise ValueError("Provide a key name")
        names = [part.strip() for part in chord.split("+")]
        symbols = [Gdk.keyval_from_name(MODIFIER.get(name, name)) for name in names]
        if len(symbols) > 5 or any(symbol in (0, Gdk.KEY_VoidSymbol) for symbol in symbols):
            raise ValueError("The chord contains an unknown key")
        events = []
        for symbol in symbols:
            for event in self.input.key_events(symbol, MODIFIER_CODES.get(symbol)):
                if event not in events:
                    events.append(event)
        with ExitStack() as releases:
            for method, code in events:
                self.input.key(method, code, 1)
                releases.callback(self.input.key, method, code, 0)
            yield

    def press_key(self, args):
        duration = self.duration(args)
        if args.get("key") is None:
            raise ValueError("Provide a key name")
        with self.held_keys(args["key"]):
            self.session.wait(duration)

    def dispatch(self, command, args):
        self.session._require_open()
        if not isinstance(args, dict):
            raise ValueError("Input must be a JSON object")
        if args.get("window") is not None:
            raise PortalError("This Wayland adapter accepts monitor operations. Window confinement is unverified.")
        test_pid = os.environ.get("DESKTOP_CONTROL_TEST_FOCUS_PID")
        if test_pid is not None and command in {"click", "drag", "move", "press_key", "scroll"}:
            from .semantics import Atspi, application_for_pid, elements

            app = application_for_pid(int(test_pid), timeout=1)
            if not any(node.get_role() == Atspi.Role.FRAME and
                       node.get_state_set().contains(Atspi.StateType.ACTIVE)
                       for node, _ in elements(app)):
                raise PortalError("Test application lost focus; input was withheld")
        if command == "get_screenshot":
            return self.screenshot()
        if command == "list_apps":
            return sorted(
                ({"id": app.get_id(), "name": app.get_display_name(), "windows": []}
                 for app in Gio.AppInfo.get_all() if app.get_id() and app.should_show()),
                key=lambda app: app["name"].casefold(),
            )
        if command == "move":
            return self.move(args)
        if command == "drag":
            return self.drag(args)
        if command == "scroll":
            return self.scroll(args)
        if command == "click":
            return self.click(args)
        if command == "press_key":
            return self.press_key(args)
        raise PortalError(f"Wayland backend does not implement {command!r}")



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mouse-size-px", type=int)
    parser.add_argument("command", choices=("server",))
    parser.parse_args()
    try:
        with ExitStack() as resources:
            mode = os.environ.get("DESKTOP_CONTROL_SKY_CONSENT", "restore")
            directory = resources.enter_context(TemporaryDirectory(prefix="desktop-control-sky-"))
            if mode == "window":
                from .sky_window import window_server
                from .window_access import WindowStopEndpoint
                server = resources.enter_context(window_server(directory, MAX_CACHED_FRAMES))
                resources.enter_context(WindowStopEndpoint(server.grant.bus, server.stop))
                SkyTransport(server.dispatch).run()
                return
            state = grant_directory()
            if mode == "restore":
                session, _ = resources.enter_context(retained_session(state, prompt_timeout=3, require_saved=True))
            elif mode == "session":
                release = resources.enter_context(session_lock(state))
                session = resources.enter_context(DesktopPortal().start())
                session.on_close(release)
            else:
                raise PortalError("Choose window, restore or session for DESKTOP_CONTROL_SKY_CONSENT")
            server = SkyWaylandServer(session, directory, resources)
            SkyTransport(server.dispatch).run()
    except (GLib.Error, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
