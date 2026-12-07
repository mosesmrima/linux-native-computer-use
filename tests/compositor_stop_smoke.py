"""Exercise external host Stop against the real compositor in a disposable GNOME login."""
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.compositor_trial import WindowGrant
from desktop_control.window_access import WindowStopEndpoint, stop_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window

# Reuse the visible-picker driver in the existing private desktop fixture.
sys.path.insert(0, str(Path(__file__).parent / "compositor-seat"))
from gnome_turn import approve, place_window


def controller(directory):
    grant = WindowGrant()
    try:
        grant.request()
        with WindowStopEndpoint(grant.bus, grant.stop) as endpoint:
            frame, = grant.call("Capture")
            if not frame or not frame.get("png"):
                raise RuntimeError("The selected window supplied no initial frame")
            (directory / "stop-session-id").write_text(endpoint.id)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    grant.require_open()
                except PermissionError:
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("The idle controller did not receive Stop")
            outcomes = [
                grant.call("State") == ("closed",),
                grant.call("Capture") == ({},),
                grant.call("Click", "(sii)", (frame["frame"], 20, 25)) == (False,),
                grant.call("Type", "(s)", ("stale",)) == (False,),
            ]
            if not all(outcomes):
                raise RuntimeError(f"An acknowledged Stop left grant authority: {outcomes}")
    finally:
        grant.bus.close_sync(None)


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    compositor, = bus.call_sync(
        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
        "GetConnectionUnixProcessID", GLib.Variant("(s)", ("org.gnome.Shell",)),
        None, Gio.DBusCallFlags.NONE, 2000, None).unpack()
    private_lab(directory, compositor)
    with ExitStack() as stack:
        editor = [sys.executable, "tests/compositor-seat/gtk.py"]
        target = launch(stack, [*editor, "Stop test", str(directory / "target")])
        place_window(bus, target, 12)
        peer = launch(stack, [*editor, "Foreground", str(directory / "peer")])
        place_window(bus, peer, 650)
        focus_private_gnome_window(peer.pid)
        worker = launch(stack, [sys.executable, __file__, "--controller", str(directory)])
        approve("Stop test", compositor)
        session = directory / "stop-session-id"
        deadline = time.monotonic() + 15
        while not session.exists():
            if worker.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Grant did not become ready for terminal Stop")
            time.sleep(0.05)
        # Invoke the same exported command as the installable codex-window launcher.
        session_id = session.read_text()
        if stop_window(session_id) != {"stopped": session_id}:
            raise RuntimeError("Missing compositor Stop acknowledgement")
        if worker.wait(timeout=6) != 0:
            raise RuntimeError("The controller retained authority after Stop")
    print("PASS: independent stop-window command revoked an idle compositor grant; "
          "a retained frame and both input operations were refused", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--controller":
        controller(Path(sys.argv[2]))
    else:
        run(Path(sys.argv[1]))
