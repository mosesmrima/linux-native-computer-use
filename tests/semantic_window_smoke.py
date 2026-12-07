#!/usr/bin/env python3
"""Verify exact AT-SPI actions across duplicate, closed and replacement windows."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.semantics import AccessibleRef, SemanticWindow, application_for_pid, elements, top_level_windows
from gtk_semantic_fixture import TITLE
from portal_capture_scope_smoke import center_pixel, private_lab

SHELL = "org.gnome.Shell"
BINDING = "org.example.NativeDesktopControl.WindowBindingLab"
BINDING_PATH = "/org/example/NativeDesktopControl/WindowBindingLab"


def button(tree, name):
    matches = [item["button"] for item in tree if item["name"] == name and "button" in item]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one button named {name!r}, found {len(matches)}")
    return matches[0]


def labels(tree):
    return {item["name"] for item in tree}


def wait_for_label(scope, label):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if label in labels(scope.observe()):
            return True
        time.sleep(0.05)
    return False


def find_window(app, slot):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        for window in top_level_windows(app):
            if any(node.get_name() == f"{slot} pending" for node, _ in elements(window)):
                return window
        time.sleep(0.05)
    raise RuntimeError(f"The {slot} fixture window was not exposed")


def assert_refused(action, message):
    try:
        action()
    except (LookupError, PermissionError):
        return
    raise RuntimeError(message)


def exercise(app, pid):
    left, right = (find_window(app, slot) for slot in ("left", "right"))
    left_ref, right_ref = AccessibleRef.from_node(left), AccessibleRef.from_node(right)
    if left.get_name() != TITLE or right.get_name() != TITLE or left_ref == right_ref:
        raise RuntimeError("The test must expose two distinct windows with the same name")
    if left_ref.provider != right_ref.provider:
        raise RuntimeError("The duplicate windows must belong to the same AT-SPI provider")
    listed = invoke_cli("windows", str(pid))
    if {(item["provider"], item["path"]) for item in listed} != {
        (left_ref.provider, left_ref.path), (right_ref.provider, right_ref.path),
    }:
        raise RuntimeError("CLI discovery did not return both exact window references")

    left_scope = SemanticWindow(app, left_ref)
    right_scope = SemanticWindow(app, right_ref)
    foreground_verified = True
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        if "right focused" in labels(right_scope.observe()):
            foreground, background = ("right", right_scope), ("left", left_scope)
            break
        if "left focused" in labels(left_scope.observe()):
            foreground, background = ("left", left_scope), ("right", right_scope)
            break
        time.sleep(0.05)
    else:
        foreground_verified = False
        foreground, background = ("right", right_scope), ("left", left_scope)
    peer_slot, peer = foreground
    target_slot, target = background
    cli_tree = invoke_cli("inspect", str(pid), "--window", target.window.provider, target.window.path)
    if f"{target_slot} pending" not in labels(cli_tree) or f"{peer_slot} pending" in labels(cli_tree):
        raise RuntimeError("CLI inspection crossed an exact window boundary")

    first_handle = button(target.observe(), "Apply")
    target_handle = button(target.observe(), "Apply")
    peer_handle = button(peer.observe(), "Apply")
    assert_refused(lambda: target.press_button(first_handle), "An old observation was accepted")
    assert_refused(lambda: target.press_button(peer_handle), "A sibling's action handle was accepted")
    target.press_button(target_handle)
    if not wait_for_label(target, f"{target_slot} applied") or f"{peer_slot} pending" not in labels(peer.observe()):
        raise RuntimeError("The action reached the wrong window")
    if foreground_verified and f"{peer_slot} focused" not in labels(peer.observe()):
        raise RuntimeError("A semantic action changed foreground focus")
    print("PASS: identical same-process window titles resolved to different semantic scopes", flush=True)

    old_scope = SemanticWindow(app, target.window)
    pending_handle = button(old_scope.observe(), "Apply")
    target.press_button(button(target.observe(), "Close this window"))
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and any(AccessibleRef.from_node(node) == target.window for node in top_level_windows(app)):
        time.sleep(0.05)
    if not invoke_cli("activate", str(pid), "--window", peer.window.provider, peer.window.path,
                      "--name", "Open replacement")["accepted"]:
        raise RuntimeError("CLI activation did not accept the selected window")
    replacement = AccessibleRef.from_node(find_window(app, "replacement"))
    if replacement == target.window:
        raise RuntimeError("The replacement reused the old provider path")
    assert_refused(lambda: old_scope.press_button(pending_handle), "The closed window still accepted an action")
    assert_refused(target.observe, "The closed window silently became its replacement")
    print("PASS: revoked and stale semantic handles could not act on a replacement window", flush=True)


def invoke_cli(*arguments):
    result = subprocess.run([sys.executable, "-m", "desktop_control", *arguments],
                            text=True, capture_output=True, timeout=10)
    if result.returncode:
        raise RuntimeError(f"CLI {arguments[0]} failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def exercise_binding(app, pid):
    from desktop_control.capture import capture_from_pipewire
    from desktop_control.portal import WINDOW
    from gnome_compositor_smoke import SCREEN, SCREEN_PATH, assert_node_removed, call, pipewire_remote, wait_for_nodes

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    dbus = "org.freedesktop.DBus"
    owner, = call(bus, dbus, "/org/freedesktop/DBus", dbus, "GetNameOwner",
                  "(s)", "org.example.NativeSemanticWindow")
    actual_pid, = call(bus, dbus, "/org/freedesktop/DBus", dbus, "GetConnectionUnixProcessID", "(s)", owner)
    if actual_pid != pid:
        raise RuntimeError("The fixture's GTK and AT-SPI owners do not identify the same process")

    def compositor_state(window):
        identifier, owner_pid, focused = call(
            bus, SHELL, BINDING_PATH, BINDING, "LookupGtkWindow", "(so)", owner, window.get_description(),
        )
        if owner_pid != pid:
            raise RuntimeError("The compositor did not report the fixture as the window owner")
        return identifier, focused

    def focus(window):
        call(bus, SHELL, BINDING_PATH, BINDING, "FocusGtkWindow", "(so)", owner, window.get_description())
        deadline = time.monotonic() + 4
        while not compositor_state(window)[1]:
            if time.monotonic() >= deadline:
                raise RuntimeError("Mutter did not focus the requested test window")
            time.sleep(0.05)

    left, right = (find_window(app, slot) for slot in ("left", "right"))
    selected_id, _ = compositor_state(left)
    if selected_id == compositor_state(right)[0]:
        raise RuntimeError("The compositor aliased two distinct same-title windows")

    session_iface = f"{SCREEN}.Session"
    session, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession", "(a{sv})", {})
    closed = []
    subscription = bus.signal_subscribe(
        SCREEN, session_iface, "Closed", session,
        None, Gio.DBusSignalFlags.NONE, lambda *_args: closed.append(True),
    )

    def check_authority():
        context = GLib.MainContext.default()
        while context.iteration(False):
            pass
        if closed:
            raise PermissionError("The compositor closed the window capture authority")
        if compositor_state(left)[0] != selected_id:
            raise PermissionError("The surface changed after the window was bound")

    try:
        stream, = call(bus, SCREEN, session, session_iface, "RecordWindow",
                       "(a{sv})", {"window-id": GLib.Variant("t", selected_id)})
        node = wait_for_nodes(bus, session, stream, service=SCREEN)
        scope = SemanticWindow(app, AccessibleRef.from_node(left), check_authority=check_authority)
        sibling = SemanticWindow(app, AccessibleRef.from_node(right))

        focus(right)

        def observe_before_focus_change():
            focus(left)
            tree = scope.observe()
            focus(right)
            return tree

        def capture_bound_window():
            check_authority()
            with pipewire_remote() as pipewire:
                png, size = capture_from_pipewire(pipewire.fileno(), (node, {"source_type": WINDOW}))
            check_authority()
            if center_pixel(png) != [0, 255, 0] or size[0] > 420:
                raise RuntimeError(f"Capture did not return the exact green window: {size}, {center_pixel(png)}")
            return png, size

        _, size = capture_bound_window()
        codex = os.environ.get("DESKTOP_CONTROL_TEST_CODEX")
        if codex:
            from codex_app_server_smoke import image_content, run_app_server_test, text_content

            def dispatch(name, arguments):
                if name == "inspect_fixture":
                    return text_content(observe_before_focus_change())
                if name == "activate_fixture":
                    scope.press_button(arguments["button"])
                    return text_content({"activated": True})
                png, _ = capture_bound_window()
                return image_content(png)

            run_app_server_test(Path(codex), dispatch, scoped_button="Apply")
        else:
            scope.press_button(button(observe_before_focus_change(), "Apply"))
        if not wait_for_label(scope, "left applied") or "right pending" not in labels(sibling.observe()):
            raise RuntimeError("The semantic action and capture disagreed about the target")
        if not compositor_state(right)[1]:
            raise RuntimeError("The semantic action switched focus from the sibling")
        print(f"PASS: compositor-bound accessibility and PipeWire targeted the same {size} window after focus changed",
              flush=True)
        waiting_handle = button(scope.observe(), "Apply")
    finally:
        try:
            call(bus, SCREEN, session, session_iface, "Stop")
        finally:
            context = GLib.MainContext.default()
            deadline = time.monotonic() + 3
            while not closed and time.monotonic() < deadline:
                context.iteration(False)
                time.sleep(0.01)
            bus.signal_unsubscribe(subscription)
    if not closed:
        raise RuntimeError("Mutter did not signal that the bound capture session closed")
    assert_node_removed(node)
    assert_refused(lambda: scope.press_button(waiting_handle), "A closed capture grant still allowed an action")
    if "left applied" not in labels(SemanticWindow(app, AccessibleRef.from_node(left)).observe()):
        raise RuntimeError("The fixture window itself should still be accessible")
    print("PASS: scoped semantic actions stopped with the capture session while the window stayed open", flush=True)


def run(directory, compositor_pid, *, bind_capture=False):
    backend = private_lab(directory, compositor_pid)
    if bind_capture and not backend.endswith(".gnome"):
        raise RuntimeError("The window binding lab requires Mutter")
    fixture = Path(__file__).with_name("gtk_semantic_fixture.py")
    with subprocess.Popen([sys.executable, fixture], text=True, stdout=subprocess.PIPE) as process:
        try:
            if process.stdout.readline().strip() != "semantic-fixture-ready":
                raise RuntimeError("The GTK semantic fixture did not start")
            app = application_for_pid(process.pid, timeout=5)
            if bind_capture:
                exercise_binding(app, process.pid)
            else:
                exercise(app, process.pid)
        finally:
            if process.poll() is None:
                process.terminate()


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]), bind_capture=sys.argv[3:] == ["--bind-capture"])
