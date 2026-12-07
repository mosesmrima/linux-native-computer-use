"""Verify same-process, identical-title windows against the installed build of the Qt plugin.

Build the fixture from the checkout with:
    c++ -std=c++17 -fPIC tests/qt_twin_fixture.cpp $(pkg-config --cflags --libs Qt6Widgets) -o build/qt-twin-fixture

Run tests/run_headless_semantics.sh or tests/run_headless_kde.sh with
DESKTOP_CONTROL_QT_TWIN_FIXTURE set to the absolute path to that fixture.
"""

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib

from desktop_control.semantics import AccessibleRef, SemanticWindow, applications_for_pid, top_level_windows
from portal_capture_scope_smoke import private_lab
from qt_surface_turn import approve_qt_window


def wait_for(check, message):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        while GLib.MainContext.default().iteration(False):
            pass
        value = check()
        if value:
            return value
        time.sleep(.08)
    raise RuntimeError(message)


def scope_for(pid, marker):
    def find():
        try:
            for app in applications_for_pid(pid, timeout=.3):
                for window in top_level_windows(app):
                    if window.get_name() != "Quarterly report":
                        continue
                    ref = AccessibleRef.from_node(window)
                    scope = SemanticWindow(app, ref)
                    if any(row.get("text") == marker for row in scope.observe()):
                        return ref
        except (GLib.Error, LookupError):
            pass
    return wait_for(find, f"Missing window for {marker}")


def connect_socket(stack, pid):
    sock = stack.enter_context(socket.socket(socket.AF_UNIX))
    sock.settimeout(5)
    sock.connect(str(Path(os.environ["XDG_RUNTIME_DIR"]) / f"native-window-bridge-{pid}.sock"))
    owner_pid, owner_uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if (owner_pid, owner_uid) != (pid, os.getuid()):
        raise RuntimeError("The test socket belongs to another process")
    return stack.enter_context(sock.makefile("rwb", buffering=0))


def send(stream, op, **args):
    stream.write(json.dumps({"op": op, **args}).encode() + b"\n")


def reply(stream):
    data = json.loads(stream.readline())
    if not data.get("ok"):
        raise RuntimeError(f"Window request refused: {data}")
    return data


def check_marker(image, expected, forbidden):
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(base64.b64decode(image["png"], validate=True))
    loader.close()
    pixbuf = loader.get_pixbuf()
    if (image["width"], image["height"]) != (400, 200) or (pixbuf.get_width(), pixbuf.get_height()) != (400, 200):
        raise RuntimeError("Frame did not have the selected window's dimensions")
    raw = pixbuf.get_pixels()
    channels = pixbuf.get_n_channels()
    colors = {raw[y * pixbuf.get_rowstride() + x * channels:y * pixbuf.get_rowstride() + x * channels + 3]
              for y in range(0, 200, 3) for x in range(0, 400, 3)}
    if expected not in colors or any(other in colors for other in forbidden):
        raise RuntimeError("The frame did not exclusively show the selected document marker")


def verify(directory, compositor_pid, fixture_bin):
    private_lab(directory, compositor_pid)
    plugin = Path(__file__).resolve().parents[1] / "build/qt-window-bridge"
    if not (plugin / "generic/libnativewindowbridge.so").is_file():
        raise RuntimeError("Build the Qt window bridge before running the test")
    log = directory / "qt-documents.jsonl"
    def read_documents():
        return {entry["slot"]: entry["text"] for entry in map(json.loads, log.read_text().splitlines())}
    with ExitStack() as stack:
        fixture = stack.enter_context(subprocess.Popen(
            [fixture_bin, str(log)], stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, "QT_QPA_PLATFORM": "wayland", "QT_PLUGIN_PATH": str(plugin),
                 "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_QPA_GENERIC_PLUGINS": "native-window-bridge"}))
        stack.callback(fixture.terminate)
        target, sibling = (scope_for(fixture.pid, slot) for slot in ("approved", "sibling"))
        if target.provider != sibling.provider or target == sibling:
            raise RuntimeError("The equal-title windows must have one provider and distinct accessible paths")
        channel = connect_socket(stack, fixture.pid)
        send(channel, "bind", provider=target.provider, path=target.path)
        approve_qt_window(fixture.pid, fixture)
        reply(channel)
        green, magenta, blue = (bytes.fromhex(c) for c in ("00bb44", "cc22aa", "3355ee"))
        def click_approved():
            # Closing the consent dialog can repaint the editor. On a stale
            # frame, inspect and validate a new image before trying again.
            send(channel, "capture")
            frame = reply(channel)
            check_marker(frame, green, (magenta, blue))
            send(channel, "click", frame=frame["frame"], x=300, y=148)
            result = json.loads(channel.readline())
            if result.get("error") == "Window changed since capture":
                return False
            if result.get("ok") is not True:
                raise RuntimeError(f"Click in the approved green window failed: {result}")
            return True
        wait_for(click_approved, "The approved window never settled after consent")
        send(channel, "type", text=" only")
        reply(channel)
        wait_for(lambda: read_documents() == {"approved": "approved only", "sibling": "sibling"},
                 "Independent widget values did not confirm the exact destination")
        fixture.stdin.write("replace\n")
        fixture.stdin.flush()
        replacement = scope_for(fixture.pid, "replacement")
        if replacement.provider != target.provider or replacement.path == target.path:
            raise RuntimeError("The replacement must have a new root in the same provider")
        if channel.readline(1):
            raise RuntimeError("Old approved socket remained live after the target closed")
        stale = connect_socket(stack, fixture.pid)
        send(stale, "bind", provider=target.provider, path=target.path)
        if json.loads(stale.readline()).get("ok") is not False or stale.readline(1):
            raise RuntimeError("The destroyed window identity authorized the replacement")
        fresh = connect_socket(stack, fixture.pid)
        send(fresh, "bind", provider=replacement.provider, path=replacement.path)
        approve_qt_window(fixture.pid, fixture)
        reply(fresh)
        send(fresh, "capture")
        check_marker(reply(fresh), blue, (green, magenta))
        if read_documents() != {"approved": "approved only", "sibling": "sibling", "replacement": "replacement"}:
            raise RuntimeError("The sibling or replacement received the approved window's input")
        print("PASS: same-title Qt documents in one PID and provider yielded only the approved green window, "
              "only its editor received text, closing it revoked the socket, its old path was refused, and "
              "the replacement returned blue pixels only after fresh approval", flush=True)


if __name__ == "__main__":
    verify(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
