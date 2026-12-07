"""Run the compositor turn against a private Mutter, with a separate human input driver."""
import os
import subprocess
import sys
import time
from pathlib import Path
from contextlib import ExitStack

from gi.repository import Gio, GLib
from electron_checks import check_overlap, check_ready, check_result
from desktop_control.semantics import Atspi, activate_button_element, application_for_pid, elements
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, SCREEN, SCREEN_PATH, call, wait_for_nodes
from gnome_qt_surface_video import Gst, recorder, prepare_foreground_keyboard
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window
from semantic_window_smoke import BINDING, BINDING_PATH, SHELL


def operator_pointer(bus, x, y, *, click):
    driver, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
    interface = REMOTE + ".Session"
    try:
        session_id, = call(bus, REMOTE, driver, "org.freedesktop.DBus.Properties", "Get",
                           "(ss)", interface, "SessionId")
        screen, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession", "(a{sv})",
                       {"remote-desktop-session-id": GLib.Variant("s", session_id)})
        stream, = call(bus, SCREEN, screen, SCREEN + ".Session", "RecordMonitor", "(sa{sv})", "Meta-0", {})
        wait_for_nodes(bus, driver, stream)
        call(bus, REMOTE, driver, interface, "NotifyPointerMotionAbsolute", "(sdd)", stream, x, y)
        time.sleep(.12)
        if click:
            for down in (True, False):
                call(bus, REMOTE, driver, interface, "NotifyPointerButton", "(ib)", 0x110, down)
    finally:
        call(bus, REMOTE, driver, interface, "Stop")


def operator_click(bus, x, y):
    operator_pointer(bus, x, y, click=True)


def approve(window_title, compositor, alternate_title=None, host_log=None):
    shell = application_for_pid(compositor)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    deadline = time.monotonic() + 35
    attempted = False
    last_names = []
    while time.monotonic() < deadline:
        if attempted and host_log and "Stop this window session with:" in host_log.read_text():
            return
        try:
            named = [(node.get_name() or "", node) for node, _ in elements(shell, limit=2000)
                     if node.get_role() == Atspi.Role.PUSH_BUTTON]
            last_names = [name for name, _ in named]
            buttons = [node for name, node in named if name and name in (window_title, alternate_title)]
        except GLib.Error:
            # Opening and dismissing a dialog can invalidate the just-read AT-SPI object.
            time.sleep(.1)
            continue
        if len(buttons) == 1:
            button = buttons[0]
            if not attempted:
                time.sleep(.8)
                rect = button.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
                if rect.width > 0 and rect.height > 0:
                    operator_click(bus, rect.x + rect.width / 2, rect.y + rect.height / 2)
                    attempted = True
                    time.sleep(.5)
            else:
                # Some headless Shell layouts expose stale screen coordinates.
                # Activate the same visible button through its accessibility action.
                try:
                    activate_button_element(button)
                except LookupError:
                    rect = button.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
                    operator_click(bus, rect.x + rect.width / 2, rect.y + rect.height / 2)
                time.sleep(.4)
        elif attempted and not buttons:
            return
        time.sleep(.1)
    raise RuntimeError(f"The private GNOME picker did not complete selection of {window_title!r} "
                       f"(attempted={attempted}, visible button names={last_names!r})")


def place_window(bus, process, x, width=614, *, title=None, stable=False):
    deadline = time.monotonic() + 20
    while process.poll() is None:
        try:
            if title is None:
                call(bus, SHELL, BINDING_PATH, BINDING, "PlaceOnlyWindowOfProcess", "(uiiii)",
                     process.pid, x, 56, width, 670)
            else:
                call(bus, SHELL, BINDING_PATH, BINDING, "PlaceNamedWindowOfProcess", "(usiiii)",
                     process.pid, title, x, 56, width, 670)
            if stable:
                time.sleep(.35)
                actual = call(bus, SHELL, BINDING_PATH, BINDING, "GetProcessWindowGeometry",
                              "(us)", process.pid, title or "")
                if tuple(actual) != (x, 56, width, 670):
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"Fixture geometry did not settle: {actual}")
                    continue
            return
        except GLib.Error:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.15)
    raise RuntimeError("The fixture exited before its window could be placed")


def run(directory, compositor):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    actual, = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
        "GetConnectionUnixProcessID", GLib.Variant("(s)", ("org.gnome.Shell",)), None, 0, 2000, None).unpack()
    private_lab(directory, actual)
    compositor = actual
    signed_in = os.environ.get("COMPOSITOR_SIGNED_IN") == "1"
    electron = os.environ.get("COMPOSITOR_ELECTRON")
    electron_mode = os.environ.get("COMPOSITOR_ELECTRON_MODE", "positive")
    if electron_mode not in ("positive", "refusal"):
        raise ValueError("Unknown Electron test mode")
    comparison = os.environ.get("COMPOSITOR_COMPARISON")
    title = "Electron window" if electron else "Venue"
    with ExitStack() as stack:
        if electron:
            target = launch(stack, [electron, "--ozone-platform=wayland", "--disable-gpu",
                           f"--user-data-dir={directory / 'profile'}", str(Path(__file__).parent.resolve() / "electron")],
                            env={**os.environ, "ELECTRON_TEST_EVENTS": str(directory / "electron-events")})
            check_ready(directory / "electron-events")
        elif comparison:
            target = launch(stack, [sys.executable, "tests/compositor-seat/compare_backends.py", "app", str(directory)])
        else:
            target = launch(stack, [sys.executable, "tests/compositor-seat/gtk.py", title, str(directory / "target-text")])
        if electron and os.environ.get("COMPOSITOR_ELECTRON_SIBLING") == "1":
            place_window(bus, target, 12, title=title, stable=True)
            place_window(bus, target, 290, width=500, title="Private memo", stable=True)
        else:
            place_window(bus, target, 12, stable=bool(comparison))
        peer = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        place_window(bus, peer, 535 if electron or comparison else 650, stable=bool(electron or comparison))
        focus_private_gnome_window(peer.pid)
        monitor = recorder(bus, stack, directory)
        cmd = [sys.executable, "-m", "desktop_control.compositor_trial", "--trace-actions", "--prompt",
               "See the approved document. Click in the editor. Type exactly 'venue confirmed for friday' "
               "then use a final window_capture to check your edit."] if signed_in else [
                   sys.executable, "tests/compositor-seat/codex_turn.py", str(directory)]
        if electron and electron_mode == "refusal":
            cmd = [sys.executable, "tests/compositor-seat/electron_refusal.py", str(directory)]
        elif electron and signed_in:
            cmd[-1] = ("Use the approved Electron window. Click in the Venue confirmation field and "
                       "type exactly 'venue confirmed for friday'. Preserve the unsaved draft. "
                       "Verify the result with a fresh window capture.")
        installed_host = os.environ.get("COMPOSITOR_CODEX_WINDOW")
        if signed_in and not (electron and electron_mode == "refusal") and installed_host:
            if not Path(installed_host).is_absolute() or not os.access(installed_host, os.X_OK):
                raise ValueError("COMPOSITOR_CODEX_WINDOW must name an absolute executable")
            cmd = [installed_host, "--compositor", "--trace-actions", "--prompt", cmd[-1]]
        if comparison:
            cmd = [sys.executable, "tests/compositor-seat/compare_backends.py", "measure", str(directory)]
        if os.environ.get("COMPOSITOR_SKY_WINDOW") == "1":
            cmd = [os.environ.get("SKY_NODE", "/usr/lib/chatgpt/resources/cua_node/bin/node"),
                   "tests/sky_window_smoke.mjs", str(directory)]
        host = launch(stack, cmd, stdout=(directory / "host.log").open("w"),stderr=subprocess.STDOUT)
        if comparison != "vercel":
            approve(title, compositor, host_log=directory / "host.log")
        operator_click(bus, 900., 220.)
        focus_private_gnome_window(peer.pid)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call,bus,REMOTE,session,interface,"Stop")
        press, field = prepare_foreground_keyboard(bus, session, directory)
        focus = directory / "focus.log"
        baseline = len(focus.read_text().splitlines())
        (directory / "peer-start").write_text(str(time.time_ns() // 1_000_000))
        (directory / "go").touch()
        sentence = "i am writing in my own notes.\n"
        sent = ""
        until = time.monotonic() + 160
        while host.poll() is None:
            if time.monotonic() > until: raise RuntimeError("The configured turn timed out")
            ch = sentence[len(sent) % len(sentence)]
            press(0xff0d if ch == "\n" else ord(ch))
            sent += ch
            time.sleep(.115)
        (directory / "peer-finish").write_text(str(time.time_ns() // 1_000_000))
        if host.returncode or not sent or field.read_text() != sent or (not electron and
                (directory / "target-text").read_text() != "venue confirmed for friday"):
            raise RuntimeError("Independent text check failed. " + (directory / "host.log").read_text())
        if electron:
            check_result(directory, electron_mode == "refusal")
        if '0' in focus.read_text().splitlines()[baseline:]:
            raise RuntimeError("The foreground app lost focus")
        time.sleep(1)
        monitor.send_event(Gst.Event.new_eos())
        result = monitor.get_bus().timed_pop_filtered(10*Gst.SECOND,Gst.MessageType.EOS | Gst.MessageType.ERROR)
        if not result or result.type != Gst.MessageType.EOS: raise RuntimeError("Recording failed")
        monitor.set_state(Gst.State.NULL)
        if electron and electron_mode == "positive" and not signed_in and os.environ.get("COMPOSITOR_ELECTRON_SIBLING") == "1":
            check_overlap(directory, "monitor.mp4", 12, 56)
        outcome = f"Electron {electron_mode} check passed" if electron else "GTK window edit verified"
        print(f"PASS: {outcome} with all {len(sent)} foreground characters and retained focus",flush=True)

if __name__ == "__main__": run(Path(sys.argv[1]),int(sys.argv[2]))
