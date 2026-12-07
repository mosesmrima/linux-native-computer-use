#!/usr/bin/env python3
"""Exercise approved capture and libei input in a disposable KWin desktop."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import GLib

from desktop_control.__main__ import await_state
from desktop_control.capture import capture_png
from desktop_control.input import send_eis_key
from desktop_control.portal import DesktopPortal, MONITOR, PortalError, WINDOW
from desktop_control.semantics import application_for_pid
from portal_capture_scope_smoke import activate_named, portal_pid, private_lab, scan


def approve(backend):
    deadline = time.monotonic() + 12
    labels = []
    while time.monotonic() < deadline:
        try:
            app = application_for_pid(portal_pid(backend), timeout=0.75)
            nodes = scan(app)
            labels = [node.get_name() for node in nodes]
            if "Remote control requested" in labels and "Share" in labels:
                activate_named(nodes, "Share")
                return
        except (GLib.Error, LookupError):
            pass
        time.sleep(0.05)
    raise RuntimeError(f"The private KDE remote control prompt was not usable: {labels}")


def observe(fixture_pid, source_type):
    portal = DesktopPortal()
    try:
        session = portal.start(devices=1, sources=source_type, prompt_timeout=18)
    except PortalError as error:
        if source_type != WINDOW or str(error) != "Requested source type 2, but the portal reported 1":
            raise
        print("PASS: requested KDE window scope rejected a monitor returned by the combined portal", flush=True)
        return
    with session:
        stream = session.require_stream(source_type=source_type)
        print("MEASURED: KDE combined stream metadata " + json.dumps(stream[1], sort_keys=True), flush=True)
        png, dimensions = capture_png(session, stream)
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or min(dimensions) < 200:
            raise RuntimeError(f"Invalid monitor capture: {dimensions}")
        fixture = application_for_pid(fixture_pid)
        if not await_state(fixture, "Fixture active", timeout=5):
            raise RuntimeError("KDE foreground fixture did not acquire focus after consent")
        fd = session.connect_eis()
        try:
            send_eis_key(Path(os.environ["DESKTOP_CONTROL_TEST_EIS_HELPER"]), fd, 66)
        finally:
            os.close(fd)
        if not await_state(fixture, "F8 key event observed"):
            raise RuntimeError("The KDE fixture did not receive the approved EIS keystroke")
        print(f"PASS: approved KDE portal captured {dimensions} and delivered F8 through libei", flush=True)


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    if not backend.endswith(".kde"):
        raise RuntimeError("This test exercises only the KDE portal")
    helper = Path(os.environ["DESKTOP_CONTROL_TEST_EIS_HELPER"])
    if not os.access(helper, os.X_OK):
        raise RuntimeError("The libei helper must be built for this test")
    with subprocess.Popen([sys.executable, "tests/gtk_fixture.py"],
                          stdout=subprocess.PIPE, text=True) as fixture:
        try:
            if fixture.stdout.readline().strip() != "fixture-ready":
                raise RuntimeError("The KDE input fixture did not start")
            for source_type in (MONITOR, WINDOW):
                with subprocess.Popen([sys.executable, __file__, "--observe", str(fixture.pid), str(source_type)]) as client:
                    try:
                        approve(backend)
                        if client.wait(timeout=40):
                            raise RuntimeError("The private KDE remote desktop client failed")
                    finally:
                        if client.poll() is None:
                            client.terminate()
        finally:
            if fixture.poll() is None:
                fixture.terminate()


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        observe(int(sys.argv[2]), int(sys.argv[3]))
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]))
