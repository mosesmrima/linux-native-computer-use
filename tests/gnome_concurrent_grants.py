"""Two independent control processes operate different clients with a human on a third."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from desktop_control.compositor_trial import WindowGrant
from desktop_control.codex import ToolError
import json
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from gnome_qt_surface_video import Gst, recorder, prepare_foreground_keyboard
from gnome_turn import approve, operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from takeover_checks import wait_for

MULTILINGUAL = "café Ελληνικά Nairobi ☃ 🌍 " + "".join(chr(0x410+i) for i in range(32))

CHORDS = ("Return", "BackSpace", "Tab", "Escape", "Left", "Right", "Up", "Down",
          "Home", "End", "Delete", "Ctrl+a", "Ctrl+z", "Shift+Left", "Shift+Right")


def title(slot, sibling=False):
    return f"Document {slot}" + (" sibling" if sibling else "")


def fixture(directory, slot):
    def create(app):
        for sibling in (True, False):
            name = title(slot, sibling)
            win = Gtk.ApplicationWindow(application=app, title=name)
            win.set_default_size(440, 510)
            view = Gtk.TextView()
            win.set_child(view)
            text = view.get_buffer()
            path = directory / (name + ".txt")
            path.write_text("")
            text.connect("changed", lambda buf, path=path:
                         path.write_text(buf.get_text(*buf.get_bounds(), True)))
            if os.environ.get("MUTTER_KEY_TEST") == "1":
                def received(_controller, keyval, _code, state, name=name):
                    key = Gdk.keyval_name(keyval)
                    if state & Gdk.ModifierType.CONTROL_MASK:
                        key = "Ctrl+" + key
                    if state & Gdk.ModifierType.SHIFT_MASK:
                        key = "Shift+" + key
                    with (directory / (name + ".keys")).open("a") as log:
                        log.write(key + "\n")
                    return False
                keys = Gtk.EventControllerKey()
                keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
                keys.connect("key-pressed", received)
                win.add_controller(keys)
            win.present()
    app = Gtk.Application(application_id=f"org.example.NativeConcurrent.{slot}")
    app.connect("activate", create)
    app.run([])


def wait(path):
    deadline = time.monotonic() + 100
    while not path.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Waiting for {path.name}")
        time.sleep(.05)


def click(grant):
    for _ in range(12):
        frame = json.loads(grant.dispatch("window_capture", {})[0]["text"])
        try:
            grant.dispatch("window_click", {"frame": frame["frame"], "x": frame["width"] // 2,
                                            "y": frame["height"] // 2})
            return
        except ToolError:
            continue
    raise RuntimeError("The text view did not accept a fresh click")


def controller(directory, slot):
    grant = WindowGrant()
    try:
        if slot == "duplicate":
            try:
                grant.request()
            except PermissionError:
                assert grant.call("State") == ("closed",)
                return
            raise AssertionError("Two grants claimed one Wayland connection")
        grant.request()
        (directory / f"ready-{slot}").touch()
        wait(directory / "go")
        other = "B" if slot == "A" else "A"
        frame, = grant.call("Capture")
        (directory / f"frame-{slot}").write_text(frame["frame"])
        wait(directory / f"frame-{other}")
        assert grant.call("Click", "(sii)", ((directory / f"frame-{other}").read_text(), 40, 50)) == (False,)
        if slot == "B":
            wait(directory / "A1")
        keys = os.environ.get("MUTTER_KEY_TEST") == "1"
        if keys:
            assert grant.call("Key", "(s)", ("Return",)) == (False,)
        click(grant)
        if keys and slot == "A":
            assert grant.call("Key", "(s)", ("Super+r",)) == (False,)
            for chord in CHORDS:
                assert grant.call("Key", "(s)", (chord,)) == (True,), chord
            receiver = directory / (title(slot) + ".keys")
            wait_for(lambda: receiver.exists() and set(CHORDS).issubset(receiver.read_text().splitlines()),
                     "GTK did not receive every supported chord")
            click(grant)
            assert grant.call("Key", "(s)", ("Ctrl+a",)) == (True,)
            assert grant.call("Key", "(s)", ("BackSpace",)) == (True,)
            wait_for(lambda: (directory / (title(slot) + ".txt")).read_text() == "", "Document did not clear")
        assert grant.call("Type", "(s)", (f"{slot}1",)) == (True,)
        (directory / f"{slot}1").touch()
        wait(directory / ("B1" if slot == "A" else "A2"))
        assert grant.call("Type", "(s)", (f"{slot}2",)) == (True,)
        (directory / f"{slot}2").touch()
        if slot == "A":
            wait(directory / "B2")
            if keys:
                grant.tools()
                value = MULTILINGUAL if grant.scope else MULTILINGUAL.replace("🌍", "")
                grant.dispatch("window_type", {"text": value})
                grant.dispatch("window_type", {"text": "!"})
                expected = "A1A2" + value + "!"
                wait_for(lambda: (directory / (title(slot) + ".txt")).read_text() == expected,
                         "Multilingual text or subsequent ASCII differs in the selected window")
                print("PASS: GTK read back multilingual text, emoji and restored ASCII", flush=True)
            grant.stop()
            assert grant.call("State") == ("closed",)
            assert grant.call("Type", "(s)", ("leak",)) == (False,)
            if keys:
                assert grant.call("Key", "(s)", ("Return",)) == (False,)
            assert grant.call("Capture") == ({},)
            (directory / "A-stopped").touch()
        else:
            wait(directory / "A-stopped")
            assert grant.call("State") == ("approved",)
            assert grant.call("Type", "(s)", ("B3",)) == (True,)
            assert grant.call("Capture")[0]
            grant.stop()
    finally:
        grant.bus.close_sync(None)


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    shell, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, shell)
    with ExitStack() as stack:
        def spawn(what, slot):
            env = dict(os.environ)
            if what == "fixture" and env.get("GTK_V7_LIBRARY_DIR"):
                env.update(LD_LIBRARY_PATH=env["GTK_V7_LIBRARY_DIR"], GTK_A11Y="atspi")
            return launch(stack, [sys.executable, __file__, what, str(directory), slot], env=env)
        for slot in ("A", "B"):
            app = spawn("fixture", slot)
            for sibling in (True, False):
                place_window(bus, app, 10 if slot == "A" else 858, width=398, title=title(slot, sibling))
        peer = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        place_window(bus, peer, 415, width=430)
        operator_click(bus, 630., 200.)
        monitor = recorder(bus, stack, directory) if os.environ.get("MUTTER_SCOPED_RECORDING") == "1" else None
        first = spawn("controller", "A")
        approve(title("A"), shell)
        wait(directory / "ready-A")
        duplicate = spawn("controller", "duplicate")
        approve(title("A", True), shell)
        assert duplicate.wait(timeout=15) == 0
        second = spawn("controller", "B")
        approve(title("B"), shell)
        wait(directory / "ready-B")
        outside = WindowGrant()
        try:
            assert outside.call("Request") == (False,)
            assert outside.call("Capture") == ({},)
        finally:
            outside.bus.close_sync(None)
        operator_click(bus, 630., 200.)
        connection, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, connection, interface, "Start")
        stack.callback(call, bus, REMOTE, connection, interface, "Stop")
        press, notes = prepare_foreground_keyboard(bus, connection, directory)
        focus = directory / "focus.log"
        baseline = len(focus.read_text().splitlines())
        (directory / "go").touch()
        sent = ""
        deadline = time.monotonic() + 25
        while first.poll() is None or second.poll() is None:
            if time.monotonic() > deadline or first.poll() not in (None, 0) or second.poll() not in (None, 0):
                raise RuntimeError("Concurrent input controllers did not complete")
            char = chr(ord("a") + len(sent) % 26)
            press(ord(char))
            sent += char
            time.sleep(.07)
        assert first.returncode == second.returncode == 0
        extra = (MULTILINGUAL if os.environ.get("GTK_V7_LIBRARY_DIR") else MULTILINGUAL.replace("🌍", "")) + "!"
        if os.environ.get("MUTTER_KEY_TEST") != "1":
            extra = ""
        for slot, text in (("A", "A1A2" + extra), ("B", "B1B2B3")):
            wait_for(lambda: (directory / (title(slot) + ".txt")).read_text() == text, f"Unexpected edits in {slot}")
            assert (directory / (title(slot, True) + ".txt")).read_text() == ""
        wait_for(lambda: sent and notes.read_text() == sent, "Foreground keystrokes did not stay in the peer")
        assert "0" not in focus.read_text().splitlines()[baseline:]
        if monitor is not None:
            time.sleep(.8)
            monitor.send_event(Gst.Event.new_eos())
            result = monitor.get_bus().timed_pop_filtered(10*Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            assert result and result.type == Gst.MessageType.EOS
            monitor.set_state(Gst.State.NULL)
        print(f"PASS: two caller PIDs interleaved window edits, duplicate-connection and cross-token calls "
              f"denied, second survived first Stop, {len(sent)} human-seat keys retained", flush=True)


if __name__ == "__main__":
    mode, directory, *extra = sys.argv[1:]
    {"run": run, "fixture": fixture, "controller": controller}[mode](Path(directory), *extra)
