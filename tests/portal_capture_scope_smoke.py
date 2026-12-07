#!/usr/bin/env python3
"""Check real Window ScreenCast approval and scope in private GNOME or KDE labs."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from desktop_control.capture import CaptureStream
from desktop_control.portal import DesktopPortal, PortalError, WINDOW
from desktop_control.semantics import Atspi, activate_button, application_for_pid, elements

TARGET = "Wayland capture target"
PEER = "Wayland capture peer"


def private_lab(directory, compositor_pid):
    desktop = os.environ["XDG_CURRENT_DESKTOP"]
    cmdline = Path(f"/proc/{compositor_pid}/cmdline").read_bytes().split(b"\0")
    compositor_env = Path(f"/proc/{compositor_pid}/environ").read_bytes().split(b"\0")
    expected = {
        "GNOME": (b"--headless", b"--wayland-display=wayland-desktop-control", "gnome"),
        "KDE": (b"--virtual", b"wayland-kde-lab", "kde"),
    }.get(desktop)
    if (not expected or not all(arg in cmdline for arg in expected[:2])
            or os.fsencode("DBUS_SESSION_BUS_ADDRESS=" + os.environ["DBUS_SESSION_BUS_ADDRESS"])
            not in compositor_env
            or Path(os.environ["XDG_RUNTIME_DIR"]) != directory / "runtime"
            or Path(os.environ["XDG_DATA_HOME"]) != directory / "data"
            or Path(os.environ["PIPEWIRE_RUNTIME_DIR"]) != directory / "runtime"):
        raise RuntimeError("Consent simulation requires a disposable compositor and its own portal state")
    return f"org.freedesktop.impl.portal.desktop.{expected[2]}"


def portal_pid(backend):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    return bus.call_sync(
        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
        "GetConnectionUnixProcessID", GLib.Variant("(s)", (backend,)),
        GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 750, None,
    ).unpack()[0]


def scan(window):
    return [node for node, _ in elements(window) if node.get_name()]


def actions(node):
    interface = node.get_action_iface()
    if interface is not None:
        for index in range(interface.get_n_actions()):
            yield interface, index, (interface.get_action_name(index) or "").casefold()


def activate_named(nodes, label):
    buttons = [node for node in nodes if node.get_name() == label]
    for node in buttons:
        for interface, index, action in actions(node):
            if action in {"click", "press", "activate", "button.click"} and interface.do_action(index):
                return
    available = [(node.get_role_name(), [name for _, _, name in actions(node)]) for node in buttons]
    raise RuntimeError(f"Could not activate {label!r} in the private dialog: {available}")


def select_gnome_row(target):
    from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call

    # This compositor-side test driver is separate from the client being asked for consent.
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
    interface = f"{REMOTE}.Session"
    parent = target.get_parent()
    target_index = target.get_index_in_parent()

    def press(code):
        for pressed in (True, False):
            call(bus, REMOTE, session, interface, "NotifyKeyboardKeycode", "(ub)", code, pressed)
        time.sleep(0.1)

    try:
        call(bus, REMOTE, session, interface, "Start")
        for _ in range(14):
            current = None
            for index in range(parent.get_child_count()):
                row = parent.get_child_at_index(index)
                row.clear_cache()
                if row.get_state_set().contains(Atspi.StateType.FOCUSED):
                    current = index
                    break
            if current == target_index:
                press(28)  # Return
                return
            if current is None:
                press(15)  # Tab into the window list
            else:
                press(108 if current < target_index else 103)  # Down or Up
    finally:
        call(bus, REMOTE, session, interface, "Stop")
    raise RuntimeError("Private keyboard driver could not focus the selected GNOME picker row")


def select_target(nodes, backend):
    tried = []
    for node in nodes:
        if node.get_name() != TARGET:
            continue
        # In the GNOME picker the title belongs to a label inside a ListBoxRow.
        for _ in range(5):
            if node is None:
                break
            role = node.get_role_name()
            tried.append(role)
            for interface, index, action in actions(node):
                tried.append((role, action))
                if action and ("activate" in action or action in {"click", "press", "toggle"}):
                    if interface.do_action(index):
                        return
            if backend.endswith(".gnome") and node.get_role() == Atspi.Role.LIST_ITEM:
                select_gnome_row(node)
                return
            node = node.get_parent()
    raise RuntimeError(f"Cannot select the target window in the test picker: {tried}")


def approve_fixture(backend):
    deadline = time.monotonic() + 12
    observations = set()
    app = None
    while time.monotonic() < deadline:
        try:
            if app is None:
                app = application_for_pid(portal_pid(backend), timeout=0.5)
            nodes = scan(app)
            labels = [node.get_name() for node in nodes]
            observations.update(labels)
            if TARGET in labels and PEER in labels:
                break
        except (GLib.Error, LookupError) as error:
            observations.add(str(error))
        time.sleep(0.1)
    else:
        raise RuntimeError(f"The isolated picker did not expose both windows: {sorted(observations)}")

    select_target(nodes, backend)
    if backend.endswith(".kde"):
        # KDE's single-source dialog accepts the selection when its card is clicked.
        return
    deadline = time.monotonic() + 3
    while True:
        try:
            activate_named(scan(app), "Share")
            return
        except (LookupError, RuntimeError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def center_pixel(png):
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(png)
    loader.close()
    pixbuf = loader.get_pixbuf()
    offset = (pixbuf.get_height() // 2 * pixbuf.get_rowstride()
              + pixbuf.get_width() // 2 * pixbuf.get_n_channels())
    return list(pixbuf.get_pixels()[offset:offset + 3])


def observe(fixture_pid):
    with DesktopPortal().start_capture(prompt_timeout=28) as session:
        stream = session.require_stream(source_type=WINDOW)
        print("MEASURED: window stream metadata " + json.dumps(stream[1], sort_keys=True), flush=True)
        if session.grant.get("devices", 0):
            raise RuntimeError("A capture-only request unexpectedly reported input devices")
        fd = session.open_pipewire()
        try:
            with CaptureStream(fd, stream, continuous=True) as reader:
                frame, dimensions = reader.grab()
                color = center_pixel(frame)
                if not (330 <= dimensions[0] <= 410 and 220 <= dimensions[1] <= 285 and color == [0, 255, 0]):
                    raise RuntimeError(f"Capture did not match the green fixture window: {dimensions}, {color}")
                print(f"MEASURED: selected window PNG {dimensions}", flush=True)
                assert_capture_ends(reader, fixture_pid)
        finally:
            os.close(fd)
        session.close()
        from gnome_compositor_smoke import assert_node_removed

        assert_node_removed(stream[0])
        print("PASS: public Window ScreenCast returned only the selected green window from two in one process",
              flush=True)


def assert_capture_ends(reader, fixture_pid):
    fixture = application_for_pid(fixture_pid)
    start = time.monotonic()
    activate_button(fixture, f"Close {TARGET}")
    deadline = start + 6
    last_frame = start
    while time.monotonic() < deadline:
        try:
            frame, _ = reader.grab(timeout=0.5, fresh=True)
        except TimeoutError:
            if time.monotonic() - last_frame < 2:
                continue
        except RuntimeError:
            pass
        else:
            if center_pixel(frame) != [0, 255, 0]:
                raise RuntimeError("Closing the selected window exposed a different frame source")
            last_frame = time.monotonic()
            continue
        remaining = {node.get_name() for node in scan(fixture)}
        if PEER not in remaining or TARGET in remaining:
            raise RuntimeError("Expected the selected target to close and its sibling to stay open")
        print(f"MEASURED: window stopped yielding captures within {time.monotonic() - start:.3f} s of close",
              flush=True)
        return
    raise RuntimeError("The selected window closed but its capture stream stayed open")


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    with subprocess.Popen([sys.executable, "tests/gtk_capture_fixture.py"],
                          stdout=subprocess.PIPE, text=True) as fixture:
        if fixture.stdout.readline().strip() != "capture-fixture-ready":
            raise RuntimeError("The window fixtures did not start")
        try:
            app = application_for_pid(fixture.pid, timeout=5)
            deadline = time.monotonic() + 4
            while not {TARGET, PEER}.issubset({node.get_name() for node in scan(app)}):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Both fixture windows must be mapped before opening the portal")
                time.sleep(0.05)
            with subprocess.Popen([sys.executable, __file__, "--observe", str(fixture.pid)]) as client:
                try:
                    approve_fixture(backend)
                    if client.wait(timeout=25):
                        raise RuntimeError("Window capture client failed")
                finally:
                    if client.poll() is None:
                        client.terminate()
        finally:
            if fixture.poll() is None:
                fixture.terminate()


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        observe(int(sys.argv[2]))
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]))
