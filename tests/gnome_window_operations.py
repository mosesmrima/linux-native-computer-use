"""Verify routed wheel input and application-exported window actions in private GNOME."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from desktop_control.compositor_trial import WindowGrant
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from gnome_qt_surface_video import prepare_foreground_keyboard
from gnome_turn import approve, operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from takeover_checks import wait_file, wait_for

TARGET = "Route wheel here"
SIBLING = "Other window of same GTK application"
BUTTON = {"target": "Apply selected document", "sibling": "Apply other document"}


def fixture(directory):
    def create(app):
        for slot, title in (("sibling", SIBLING), ("target", TARGET)):
            win = Gtk.ApplicationWindow(application=app, title=title)
            win.set_default_size(500, 460)
            metadata = [app.get_dbus_connection().get_unique_name(),
                        f"{app.get_dbus_object_path()}/window/{win.get_id()}"]
            (directory / (slot + "-identity")).write_text(json.dumps(metadata))
            for name in ("record", "disabled", "parameter", slot):
                parameter = GLib.VariantType.new("s") if name == "parameter" else None
                action = Gio.SimpleAction.new(name, parameter)
                action.set_enabled(name != "disabled")
                action.connect("activate", lambda obj, _p, slot=slot:
                               (directory / (slot + "-action")).write_text(obj.get_name()))
                win.add_action(action)
            scroll = Gtk.ScrolledWindow()
            canvas = Gtk.DrawingArea()
            canvas.set_content_height(2000)
            canvas.set_content_width(2200)
            drag = Gtk.GestureDrag()
            drag.set_button(1)
            drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            drag.connect("drag-end", lambda _drag, dx, dy, slot=slot:
                         (directory / (slot + "-drag")).write_text(json.dumps([dx, dy])))
            canvas.add_controller(drag)
            scroll.set_child(canvas)
            for axis, adjustment in (("x", scroll.get_hadjustment()), ("y", scroll.get_vadjustment())):
                location = directory / f"{slot}-{axis}"
                location.write_text("0")
                adjustment.connect("value-changed", lambda adj, path=location:
                                   path.write_text(str(adj.get_value())))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            button = Gtk.Button(label=BUTTON[slot])
            button.connect("clicked", lambda _button, slot=slot:
                           (directory / (slot + "-button")).touch())
            scroll.set_vexpand(True)
            box.append(button)
            box.append(scroll)
            win.set_child(box)
            win.present()
    app = Gtk.Application(application_id="org.example.MutterScopedActions")
    app.connect("activate", create)
    app.run([])


def scroll(grant, dx, dy):
    for _ in range(12):
        frame, = grant.call("Capture")
        args = frame["frame"], frame["width"] // 2, frame["height"] // 2, dx, dy
        if grant.call("Scroll", "(siidd)", args) == (True,):
            return args
    raise RuntimeError("Could not scroll the approved viewport")


def controller(directory):
    grant, outsider = WindowGrant(), WindowGrant()
    try:
        grant.request()
        wait_file(directory / "go")
        identity = tuple(json.loads((directory / "target-identity").read_text()))
        assert grant.call("SemanticTarget") == identity
        assert outsider.call("SemanticTarget") == ("", "")
        assert outsider.call("AccessibleTarget") == ("", "")
        actions, = grant.call("WindowActions")
        assert {"record", "target"}.issubset(actions), actions
        assert not {"sibling", "disabled", "parameter"}.intersection(actions), actions
        assert outsider.call("WindowActions") == ([],)
        assert outsider.call("ActivateWindowAction", "(s)", ("record",)) == (False,)
        for name in ("sibling", "disabled", "parameter"):
            assert grant.call("ActivateWindowAction", "(s)", (name,)) == (False,)
        assert grant.call("ActivateWindowAction", "(s)", ("record",)) == (True,)
        wait_for(lambda: (directory / "target-action").is_file(), "Selected action did not run")
        assert (directory / "target-action").read_text() == "record"
        assert not (directory / "sibling-action").exists()
        if os.environ.get("GTK_V7_LIBRARY_DIR"):
            from joint_semantics import verify
            verify(grant, BUTTON["target"], BUTTON["sibling"])
            wait_for(lambda: (directory / "target-button").exists(), "Accessible target button did not activate")
            assert not (directory / "sibling-button").exists()
        frame, = grant.call("Capture")
        args = frame["frame"], frame["width"] // 2, frame["height"] // 2, 0., 1.
        assert outsider.call("Scroll", "(siidd)", args) == (False,)
        for dx, dy in ((0., 0.), (0., 11.), (1.5, 0.)):
            frame, = grant.call("Capture")
            assert grant.call("Scroll", "(siidd)", (frame["frame"], 200, 200, dx, dy)) == (False,)
        frame, = grant.call("Capture")
        assert grant.call("Scroll", "(siidd)", (frame["frame"], -1, 0, 1., 0.)) == (False,)
        for _ in range(12):
            frame, = grant.call("Capture")
            x, y = frame["width"] // 3, frame["height"] // 2
            gesture = (frame["frame"], x, y, x + 96, y + 58)
            if grant.call("Drag", "(siiii)", gesture) == (True,):
                break
        else:
            raise RuntimeError("Drag refused inside the selected widget")
        wait_file(directory / "target-drag")
        dx, dy = json.loads((directory / "target-drag").read_text())
        assert abs(dx - 96) < 2 and abs(dy - 58) < 2, (dx, dy)
        assert not (directory / "sibling-drag").exists()
        assert grant.call("Drag", "(siiii)", gesture) == (False,)
        frame, = grant.call("Capture")
        assert grant.call("Drag", "(siiii)", (frame["frame"], x, y, -1, y)) == (False,)
        args = scroll(grant, 0., 3.)
        assert grant.call("Scroll", "(siidd)", args) == (False,)
        assert grant.call("Type", "(s)", ("x",)) == (False,)
        wait_for(lambda: float((directory / "target-y").read_text() or 0) > 0, "Vertical wheel did not move content")
        scroll(grant, 2., 0.)
        wait_for(lambda: float((directory / "target-x").read_text() or 0) > 0, "Horizontal wheel did not move content")
        assert all(float((directory / f"sibling-{a}").read_text()) == 0 for a in ("x", "y"))
        frame, = grant.call("Capture")
        grant.stop()
        assert grant.call("Scroll", "(siidd)", (frame["frame"], 200, 200, 0., 1.)) == (False,)
        assert grant.call("Drag", "(siiii)", gesture) == (False,)
        assert grant.call("ActivateWindowAction", "(s)", ("record",)) == (False,)
        assert grant.call("WindowActions") == ([],)
        assert grant.call("SemanticTarget") == grant.call("AccessibleTarget") == ("", "")
    finally:
        grant.bus.close_sync(None)
        outsider.bus.close_sync(None)


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    owner, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, owner)
    with ExitStack() as stack:
        environment = os.environ.copy()
        if libdir := os.environ.get("GTK_V7_LIBRARY_DIR"):
            environment["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (libdir, environment.get("LD_LIBRARY_PATH"))))
            environment["GTK_A11Y"] = "atspi"
        app = launch(stack, [sys.executable, __file__, "fixture", str(directory)], env=environment)
        place_window(bus, app, 15, title=SIBLING)
        place_window(bus, app, 15, title=TARGET)
        peer = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        place_window(bus, peer, 540)
        driver = launch(stack, [sys.executable, __file__, "controller", str(directory)])
        approve(TARGET, owner)
        operator_click(bus, 920., 200.)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        press, notes = prepare_foreground_keyboard(bus, session, directory)
        focus = directory / "focus.log"
        baseline = len(focus.read_text().splitlines())
        (directory / "go").touch()
        sent = ""
        deadline = time.monotonic() + 30
        while driver.poll() is None:
            if time.monotonic() > deadline:
                raise TimeoutError("Window operations test timed out")
            char = chr(ord("a") + len(sent) % 26)
            press(ord(char))
            sent += char
            time.sleep(.08)
        if driver.returncode:
            raise RuntimeError("Window operations controller failed")
        wait_for(lambda: sent and notes.read_text() == sent, "Independent foreground typing changed")
        assert "0" not in focus.read_text().splitlines()[baseline:]
        print("PASS: pinned GTK window identity, scoped action, native drag and two-axis scrolling, "
              f"same-process sibling unchanged, {len(sent)} foreground keys, outsider and Stop refusals", flush=True)


if __name__ == "__main__":
    {"run": run, "fixture": fixture, "controller": controller}[sys.argv[1]](Path(sys.argv[2]))
