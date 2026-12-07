#!/usr/bin/env python3
"""Observe the shipped GNOME portal's prompt in an isolated compositor."""

import os
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.portal import DesktopPortal, PortalError
from desktop_control.semantics import application_for_pid, snapshot

GNOME_PORTAL = "org.freedesktop.impl.portal.desktop.gnome"


def start_without_approval():
    try:
        with DesktopPortal().start(devices=1, sources=1, prompt_timeout=14):
            raise RuntimeError("Portal granted a session without the user approving it")
    except PortalError as error:
        if str(error) != "Start timed out":
            raise
    print("PASS: combined GNOME portal request required consent and timed out closed", flush=True)


def observe_prompt():
    with subprocess.Popen([sys.executable, __file__, "request"], stdout=subprocess.PIPE, text=True) as client:
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            deadline = time.monotonic() + 12
            app = None
            nodes = []
            while time.monotonic() < deadline:
                try:
                    if app is None:
                        result = bus.call_sync(
                            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                            "GetConnectionUnixProcessID", GLib.Variant("(s)", (GNOME_PORTAL,)),
                            GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 1_000, None,
                        )
                        app = application_for_pid(result.unpack()[0], timeout=0.5)
                    nodes = snapshot(app)
                    if any(node["name"] == "Remote Desktop" for node in nodes):
                        break
                except (GLib.Error, LookupError):
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"GNOME portal consent dialog was not exposed: {nodes}")
            print("PASS: observed GNOME portal consent dialog on the test desktop", flush=True)
            output, _ = client.communicate(timeout=18)
            if client.returncode != 0:
                raise RuntimeError(f"Prompt test returned {client.returncode}")
            print(output, end="", flush=True)
        finally:
            if client.poll() is None:
                client.terminate()


if __name__ == "__main__":
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if runtime.name != "runtime" or os.environ.get("WAYLAND_DISPLAY") != "wayland-desktop-control":
        raise SystemExit("Run only in the test compositor")
    if sys.argv[1:] == ["request"]:
        start_without_approval()
    else:
        observe_prompt()
