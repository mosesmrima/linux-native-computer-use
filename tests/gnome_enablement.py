"""Probe the operator interface without requesting access or sending input."""
import os
from pathlib import Path
import sys

from gi.repository import Gio, GLib

from gnome_compositor_smoke import call


def probe(directory, mode):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    shell = "org.gnome.Shell"
    pid, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "GetConnectionUnixProcessID", "(s)", shell)
    env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    enabled = mode in ("opt-in", "alternate-socket")
    socket = "wayland-opted-in" if mode == "alternate-socket" else "wayland-desktop-control"
    if (b"--headless" not in cmd or os.fsencode(f"--wayland-display={socket}") not in cmd or
            os.fsencode(f"XDG_RUNTIME_DIR={directory}/runtime") not in env or
            any(v.startswith(b"NATIVE_WINDOW_CONTROL_TRIAL=") for v in env) or
            (b"NATIVE_WINDOW_CONTROL=1" in env) != enabled):
        raise RuntimeError("Unexpected private compositor environment")
    if not enabled:
        extension, = bus.call_sync(
            "org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions", "org.gnome.Shell.Extensions",
            "GetExtensionInfo", GLib.Variant("(s)", ("window-trial@native-desktop-control",)),
            None, Gio.DBusCallFlags.NONE, 20000, None).unpack()
        if extension.get("state") != 1:
            raise RuntimeError(f"Operator extension did not load: {extension.get('error')}")
    # An ordinary client cannot enable an existing compositor through its environment.
    os.environ["NATIVE_WINDOW_CONTROL"] = "1"
    interface = (bus, shell, "/WindowControlTrial", "org.example.Mutter.WindowControlTrial")
    try:
        state, = call(*interface, "State")
    except GLib.Error as error:
        if enabled or Gio.DBusError.get_remote_error(error) != "org.freedesktop.DBus.Error.UnknownMethod":
            raise
        print("PASS: operator extension loaded without either switch and exported no window-control endpoint")
        return
    if not enabled or state != "closed" or call(*interface, "Capture") != ({},):
        raise RuntimeError("Expected an enabled endpoint with no window grant")
    print(f"PASS: compositor opted in on {socket}, old trial switch absent, capture requires a grant")


if __name__ == "__main__":
    probe(Path(sys.argv[1]), sys.argv[2])
