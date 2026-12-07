"""Read a synthetic clipboard from two ordinary GTK apps across a compositor grant."""
from contextlib import ExitStack
import json
from pathlib import Path
import os
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from desktop_control.compositor_trial import WindowGrant
from gnome_compositor_smoke import call
from gnome_turn import approve, operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window


def wait_for(path, timeout=12):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for {path}")
        time.sleep(.05)


def app(directory, owner):
    gtk = Gtk.Application()

    def create(application):
        window = Gtk.ApplicationWindow(application=application, title="Owner" if owner else "Reader",
                                       default_width=420, default_height=380)
        field = Gtk.TextView()
        window.set_child(field)
        display = window.get_display()
        clipboards = [display.get_clipboard(), display.get_primary_clipboard()]
        handled = set()
        pending = {}
        def receive(clipboard, result, data):
            phase, index = data
            try:
                pending[phase][index] = clipboard.read_text_finish(result) or ""
            except GLib.Error:
                pending[phase][index] = ""
            if None not in pending[phase]:
                (directory / (phase + ".json")).write_text(json.dumps(pending[phase]))
        def publish_after_key(_controller, key, _code, _modifiers):
            if owner and key == 0xffc5 and (directory / "publish").exists():
                for clipboard, value in zip(clipboards, ("ordinary value", "primary value")):
                    clipboard.set(value)
                (directory / "published").touch()
                return True
            return False

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", publish_after_key)
        window.add_controller(keys)
        def tick():
            if not owner:
                for phase in ("before", "during", "after"):
                    if phase not in handled and (directory / phase).exists():
                        handled.add(phase)
                        pending[phase] = [None, None]
                        for i, clipboard in enumerate(clipboards):
                            clipboard.read_text_async(None, receive, (phase, i))
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(50, tick)
        window.present()
        field.grab_focus()
    gtk.connect("activate", create)
    gtk.run([])


def controller(directory):
    grant = WindowGrant()
    try:
        grant.request()
        wait_for(directory / "go")
        frame, = grant.call("Capture")
        if grant.call("Click", "(sii)", (frame["frame"], frame["width"] // 2,
                                       frame["height"] // 2)) != (True,):
            raise RuntimeError("Failed to give the private logical keyboard focus")
        (directory / "active").touch()
        wait_for(directory / "finished")
    finally:
        grant.stop()


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    shell, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                  "org.freedesktop.DBus", "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, shell)
    with ExitStack() as stack:
        reader = launch(stack, [sys.executable, __file__, "reader", str(directory)],
                        env={**os.environ, "WAYLAND_DEBUG": "client"},
                        stderr=stack.enter_context((directory / "reader.log").open("w")))
        place_window(bus, reader, 12)
        owner = launch(stack, [sys.executable, __file__, "owner", str(directory)],
                       env={**os.environ, "WAYLAND_DEBUG": "client"},
                       stderr=stack.enter_context((directory / "owner.log").open("w")))
        place_window(bus, owner, 650)
        operator_click(bus, 900., 300.)
        focus_private_gnome_window(owner.pid)
        time.sleep(.2)
        (directory / "publish").touch()
        from gnome_compositor_smoke import REMOTE, REMOTE_PATH
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        deadline = time.monotonic() + 8
        while not (directory / "published").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("GTK clipboard producer did not receive a physical F8")
            for down in (True, False):
                call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", 0xffc5, down)
            time.sleep(.15)

        def read(phase):
            (directory / phase).touch()
            result = directory / (phase + ".json")
            wait_for(result)
            return json.loads(result.read_text())

        operator_click(bus, 250., 300.)
        focus_private_gnome_window(reader.pid)
        time.sleep(.2)
        normal = read("before")
        if normal != ["ordinary value", "primary value"]:
            raise RuntimeError(f"Physical focus did not deliver both test selections: {normal}")
        operator_click(bus, 900., 300.)
        driver = launch(stack, [sys.executable, __file__, "controller", str(directory)])
        approve("Reader", shell)
        operator_click(bus, 900., 300.)
        (directory / "go").touch()
        wait_for(directory / "active")
        if read("during") != ["", ""]:
            raise RuntimeError("A physical selection was readable in agent context")
        (directory / "finished").touch()
        if driver.wait(timeout=10):
            raise RuntimeError("The controller failed to stop")
        operator_click(bus, 250., 300.)
        focus_private_gnome_window(reader.pid)
        time.sleep(.2)
        if read("after") != normal:
            raise RuntimeError("Ordinary GTK selection access failed after Stop and human focus")
        print("PASS: ordinary and primary selections readable with human focus, isolated "
              "with agent focus, restored after Stop and physical takeover", flush=True)


if __name__ == "__main__":
    mode, directory = sys.argv[1], Path(sys.argv[-1])
    if mode in ("reader", "owner"):
        app(directory, mode == "owner")
    elif mode == "controller":
        controller(directory)
    else:
        run(directory)
