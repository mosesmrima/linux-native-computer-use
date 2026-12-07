"""Independent operator takes an already-approved Electron client back from the agent."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys

from gi.repository import Gio

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from electron_checks import check_ready
from takeover_checks import (assert_no_human_offers, controller, event_state, expected_agent_text, wait_file, wait_for,
                             wait_for_human_offers)
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from gnome_qt_surface_video import prepare_foreground_keyboard
from gnome_turn import approve, operator_click, operator_pointer, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    owner, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                  "org.freedesktop.DBus", "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, owner)
    events = directory / "electron-events"
    trace = directory / "wayland.log"
    target_dir = Path(__file__).resolve().parent / "compositor-seat" / "electron"
    with ExitStack() as stack:
        target = launch(stack, [os.environ["COMPOSITOR_ELECTRON"], "--ozone-platform=wayland",
                                "--disable-gpu", f"--user-data-dir={directory / 'profile'}",
                                str(target_dir)], env={**os.environ, "ELECTRON_TEST_EVENTS": str(events),
                                                       "WAYLAND_DEBUG": "client"},
                        stderr=stack.enter_context(trace.open("w")))
        check_ready(events)
        place_window(bus, target, 12)
        peer = launch(stack, [sys.executable, str(target_dir.parent / "gtk.py"), "My notes",
                              str(directory / "user-text"), str(directory / "focus.log")],
                      env={**os.environ, "COMPOSITOR_ELECTRON_MODE": "takeover"})
        place_window(bus, peer, 650)
        focus_private_gnome_window(peer.pid)
        driver = launch(stack, [sys.executable, __file__, "controller", str(directory)])
        approve("Electron window", owner)
        operator_click(bus, 900., 220.)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        press, notes = prepare_foreground_keyboard(bus, session, directory)
        press(0xffc6)  # F9 asks the foreground GTK fixture to publish the private selections.
        wait_file(directory / "selections-ready")
        def physical_keycode(code, down):
            call(bus, REMOTE, session, interface, "NotifyKeyboardKeycode", "(ub)", code, down)

        physical_keycode(42, True)  # Hold the human's left Shift through the agent's edit.
        (directory / "go").touch()
        wait_file(directory / "agent-done")
        expected = expected_agent_text()
        wait_for(lambda: event_state(events) == expected, "Electron did not receive the agent edit")
        assert_no_human_offers(trace)
        physical_keycode(35, True)  # Linux KEY_H
        physical_keycode(35, False)
        physical_keycode(42, False)
        wait_for(lambda: notes.read_text() == "H", "The physical keyboard lost the human Shift state")
        operator_pointer(bus, 180., 470., click=False)
        (directory / "taken").touch()
        wait_file(directory / "revoked")
        operator_click(bus, 180., 470.)
        control = 0xffe3
        call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", control, True)
        try:
            press(0xff57)  # Ctrl+End
        finally:
            call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", control, False)
        press(ord("q"))
        if driver.wait(timeout=10):
            raise RuntimeError("The controller retained access after human takeover")
        wait_for(lambda: event_state(events) == expected + "q",
                 "The renderer did not acknowledge its first human key after takeover")
        remaining = event_state(events)
        if remaining != expected + "q" or notes.read_text() != "H":
            raise RuntimeError(f"Human keyboard failed to hand off cleanly: {remaining!r} {notes.read_text()!r}")
        call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", control, True)
        try:
            press(ord("v"))
        finally:
            call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", control, False)
        wait_for(lambda: event_state(events) == remaining + "private peer clipboard",
                 "The normal foreground clipboard failed to reach Electron after takeover")
        wait_for_human_offers(trace)
        print("PASS: human takeover restored pointer, keyboard and clipboard, protected the "
              "human clipboard and primary selection during the agent edit, and revoked the grant", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "controller":
        controller(Path(sys.argv[2]))
    else:
        run(Path(sys.argv[1]))
