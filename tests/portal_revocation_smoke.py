"""Exercise desktop-initiated stop of an approved, in-use RemoteDesktop session."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.__main__ import await_state
from desktop_control.grant import grant_directory, read_token, retained_session, session_lock
from desktop_control.portal import PortalError
from desktop_control.semantics import AccessibleRef, Atspi, SemanticWindow, activate_button, application_for_pid, elements, top_level_windows
from desktop_control.sky_server import SkyWaylandServer
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, SCREEN, SCREEN_PATH, call, wait_for_nodes
from gnome_portal_restore_smoke import enable_keyboard, wait_for_dialog
from kde_portal_remote_smoke import approve as approve_kde
from portal_capture_scope_smoke import activate_named, portal_pid, private_lab, scan


def wait_until(check, label, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.01)
    raise RuntimeError(f"Timed out waiting for {label}")


def stop_gnome(compositor_pid, before_stop):
    # Send a real pointer press to the Shell panel from a separate test seat client.
    shell = application_for_pid(compositor_pid)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    driver, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
    interface = f"{REMOTE}.Session"
    try:
        driver_id, = call(bus, REMOTE, driver, "org.freedesktop.DBus.Properties", "Get",
                          "(ss)", interface, "SessionId")
        screen, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession",
                       "(a{sv})", {"remote-desktop-session-id": GLib.Variant("s", driver_id)})
        stream, = call(bus, SCREEN, screen, f"{SCREEN}.Session", "RecordMonitor", "(sa{sv})", "Meta-0", {})
        wait_for_nodes(bus, driver, stream)

        def stop_button():
            for node, _ in elements(shell, limit=1500):
                if node.get_name() == "Stop Screen Sharing":
                    rect = node.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
                    if 0 <= rect.x < 1024 and 0 <= rect.y < 768 and rect.width > 0 and rect.height > 0:
                        return rect
        rect = wait_until(stop_button, "GNOME Shell's Stop Screen Sharing button")
        call(bus, REMOTE, driver, interface, "NotifyPointerMotionAbsolute", "(sdd)",
             stream, rect.x + rect.width / 2, rect.y + rect.height / 2)
        before_stop()
        started = time.monotonic_ns()
        call(bus, REMOTE, driver, interface, "NotifyPointerButton", "(ib)", 0x110, True)
        try:
            call(bus, REMOTE, driver, interface, "NotifyPointerButton", "(ib)", 0x110, False)
        except GLib.Error:
            pass  # The panel stops the test driver as well.
        return started
    finally:
        try:
            call(bus, REMOTE, driver, interface, "Stop")
        except GLib.Error:
            pass


def stop_kde(backend, before_stop):
    # This is the same exported menu and End action used by a Plasma tray host.
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    names, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames")
    items = []
    owner = portal_pid(backend)
    for name in names:
        if not name.startswith(":"):
            continue
        try:
            if portal_pid(name) != owner:
                continue
            menu, = call(bus, name, "/StatusNotifierItem", "org.freedesktop.DBus.Properties", "Get",
                         "(ss)", "org.kde.StatusNotifierItem", "Menu")
        except GLib.Error:
            continue
        items.append((name, menu))
    if len(items) != 1:
        raise RuntimeError(f"Expected one active portal tray item, found {items}")
    dest, menu = items[0]
    interface = "com.canonical.dbusmenu"
    _, (_, _, children) = call(bus, dest, menu, interface, "GetLayout", "(iias)", 0, -1, ["label", "enabled"])
    ends = [entry for entry, props, _ in children
            if props.get("label", "").replace("&", "") == "End" and props.get("enabled", True)]
    if len(ends) != 1:
        raise RuntimeError(f"No unique End action on portal tray menu: {children}")
    before_stop()
    started = time.monotonic_ns()
    call(bus, dest, menu, interface, "Event", "(isvu)", ends[0], "clicked", GLib.Variant("s", ""), 0)
    return started


def node_serial(node):
    info = subprocess.run(["pw-cli", "info", str(node)], capture_output=True, text=True, timeout=2)
    for line in info.stdout.splitlines():
        prop, _, value = line.strip().removeprefix("*").strip().partition(" = ")
        if prop == "object.serial":
            return int(value.strip('"'))
    if "unknown global" in (info.stderr + info.stdout).lower():
        return None
    raise RuntimeError(f"Cannot identify PipeWire global {node}: {info.stderr} {info.stdout}")


def client(directory, busy):
    with ExitStack() as resources:
        session, _ = resources.enter_context(retained_session(grant_directory(), prompt_timeout=20))
        sky = SkyWaylandServer(session, directory, resources)
        fixture = resources.enter_context(subprocess.Popen([sys.executable, "tests/gtk_fixture.py"],
            env={**os.environ, "DESKTOP_CONTROL_FULLSCREEN_FIXTURE": "0",
                 "DESKTOP_CONTROL_KEY_LOG": str(directory / "keys"),
                 "DESKTOP_CONTROL_RELEASE_LOG": str(directory / "released")},
            stdout=subprocess.DEVNULL))
        resources.callback(fixture.terminate)
        app = application_for_pid(fixture.pid)
        if not await_state(app, "Fixture active", timeout=1):
            # GNOME can return to its activity overview when the consent dialog exits.
            sky.press_key({"key": "Escape"})
            sky.press_key({"key": "Alt+Tab"})
        if not await_state(app, "Fixture active", timeout=4):
            raise RuntimeError("Fixture did not receive keyboard focus")
        frame = Path(sky.screenshot()[0]["filepath"])
        root, = top_level_windows(app)
        scope = SemanticWindow(app, AccessibleRef.from_node(root), check_authority=session._require_open)
        session.on_close(scope.close)
        button, = [e["button"] for e in scope.observe() if "button" in e and e["name"] == "Semantic test"]
        if not busy:
            sky.input.key("key", 66, 1)
            if not await_state(app, "F8 key event observed"):
                raise RuntimeError("Pre-stop key-down did not reach GTK")
        before = node_serial(sky.stream[0])
        if before is None:
            raise RuntimeError("Expected a live PipeWire serial")
        session.on_close(lambda: (directory / "closed").write_text(str(time.monotonic_ns())))
        (directory / "ready").touch()
        sky.run()  # Exercise the production idle event loop until the parent closes stdin.
        if not session.closed or sky.input.sender is not None or frame.exists() or not scope.closed:
            raise RuntimeError("Idle adapter kept a grant, EIS device, frame file or semantic authority")
        with session_lock(grant_directory()):
            pass
        for operation in [sky.screenshot, lambda: sky.input.key("key", 67, 1), session.open_pipewire,
                          lambda: sky.capture.grab(timeout=0.5, fresh=True), lambda: scope.press_button(button)]:
            try:
                operation()
            except (PortalError, LookupError):
                continue
            raise RuntimeError("A post-stop operation succeeded")
        deadline = time.monotonic() + 3
        while node_serial(sky.stream[0]) == before and time.monotonic() < deadline:
            time.sleep(0.1)
        source_gone = node_serial(sky.stream[0]) != before
        activate_button(app, "Semantic test")
        if not await_state(app, "Semantic action observed"):
            raise RuntimeError("Independent accessibility check did not reach the fixture")
        if "F9" in (directory / "keys").read_text():
            raise RuntimeError("A post-stop key reached the application")
        released = directory / "released"
        (directory / "observed.json").write_text(json.dumps({
            "source_gone": source_gone, "key_up": released.read_text() if released.exists() else "",
        }))


def verify_restore():
    # Operate exclusively on the disposable permission store checked by private_lab.
    command = [sys.executable, "-m", "desktop_control", "grant", "--verify-only", "--prompt-timeout", "3"]
    started = time.monotonic()
    restored = subprocess.run(command, capture_output=True, text=True, timeout=9)
    if restored.returncode:
        if "Start timed out" not in restored.stderr:
            raise RuntimeError(f"Unexpected restoration failure: {restored.stderr}")
        print("PASS: after the desktop stopped sharing, the previous grant required fresh consent", flush=True)
        return
    grant = json.loads(restored.stdout)
    if not grant["previous_token_supplied"] or set(grant["devices"]) != {"pointer", "keyboard"}:
        raise RuntimeError("Restored grant had unexpected devices")
    print(f"MEASURED: a separate process restored the saved monitor and input grant after stop in "
          f"{(time.monotonic() - started)*1000:.1f} ms", flush=True)
    store = "org.freedesktop.impl.portal.PermissionStore"
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    call(bus, store, "/org/freedesktop/impl/portal/PermissionStore", store, "Delete",
         "(ss)", "remote-desktop", read_token(grant_directory()))
    retry = subprocess.run(command, capture_output=True, text=True, timeout=9)
    if retry.returncode == 0 or "Start timed out" not in retry.stderr:
        raise RuntimeError("Forgetting the saved grant did not require fresh consent")
    print("PASS: removing the saved authorization forced a new desktop consent prompt", flush=True)


def run(directory, compositor_pid, busy):
    backend = private_lab(directory, compositor_pid)
    work = directory / "revoke"
    work.mkdir(mode=0o700)
    with subprocess.Popen([sys.executable, __file__, "--client", str(work), *(["--busy"] if busy else [])],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          env={**os.environ, "DESKTOP_CONTROL_SKY_INPUT": "eis"}) as child:
        try:
            if backend.endswith(".gnome"):
                dialog = wait_for_dialog()
                enable_keyboard(dialog)
                for node in scan(dialog):
                    if "remember this selection" in node.get_name().lower() and node.get_role() == Atspi.Role.CHECK_BOX:
                        if not node.get_state_set().contains(Atspi.StateType.CHECKED):
                            activate_named([node], node.get_name())
                        break
                activate_named(scan(dialog), "Share")
            else:
                approve_kde(backend)
            def ready():
                if child.poll() is not None:
                    raise RuntimeError("Revocation client exited during setup")
                return (work / "ready").exists()
            wait_until(ready, "authorized capture and key-down", timeout=12)
            hold_started = None
            def arm_hold():
                nonlocal hold_started
                if busy:
                    hold_started = time.monotonic()
                    child.stdin.write(json.dumps({"id": 99, "command": "press_key",
                                                  "input": {"key": "F8", "duration": 2500}}) + "\n")
                    child.stdin.flush()
                    wait_until(lambda: (work / "keys").exists() and "F8" in (work / "keys").read_text(),
                               "GTK to receive F8 before pressing Stop", timeout=1.5)

            if backend.endswith(".gnome"):
                started = stop_gnome(compositor_pid, arm_hold)
            else:
                started = stop_kde(backend, arm_hold)
            closed = wait_until(lambda: (work / "closed").read_text() if (work / "closed").exists() else None,
                                "idle adapter to observe external closure")
            if busy:
                import select
                if not select.select([child.stdout], [], [], 1)[0]:
                    raise RuntimeError("The in-progress gesture did not reply promptly after stop")
                reply = json.loads(child.stdout.readline())
                elapsed = time.monotonic() - hold_started
                if reply.get("id") != 99 or reply.get("ok") or "closed" not in reply["error"].lower() or elapsed >= 2:
                    raise RuntimeError(f"Expected interrupted hold; got {reply} after {elapsed:.3f} seconds")
                print(f"MEASURED: interrupted 2500 ms key hold returned to host {elapsed*1000:.1f} ms after request",
                      flush=True)
            # The previous connection no longer holds the input lock while its host is idle.
            def seat_released():
                try:
                    with session_lock(grant_directory()):
                        return True
                except PortalError:
                    return False
            wait_until(seat_released, "idle adapter to release the input lock")
            if list(work.glob("frame-*.jpg")):
                raise RuntimeError("Idle adapter still had a cached screenshot after releasing the seat")
            commands = [("get_screenshot", {}), ("press_key", {"key": "F9"})]
            packet = "".join(json.dumps({"id": i, "command": command, "input": args}) + "\n"
                             for i, (command, args) in enumerate(commands))
            replies, _ = child.communicate(packet, timeout=12)
            if child.returncode:
                raise RuntimeError("Revocation client failed")
            decoded = [json.loads(line) for line in replies.splitlines()]
            if len(decoded) != 2 or any(r["id"] != i or r["ok"] or "closed" not in r["error"].lower()
                                         for i, r in enumerate(decoded)):
                raise RuntimeError(f"Idle host accepted an operation after stop: {decoded}")
            evidence = json.loads((work / "observed.json").read_text())
            releases = [int(line.split()[0]) for line in evidence["key_up"].splitlines() if line.endswith(" F8")]
            if not releases:
                raise RuntimeError("GTK did not report releasing the previously held F8")
            release_ms = (releases[0] * 1000 - started) / 1e6
            print(f"MEASURED: desktop stop to client Closed {(int(closed) - started)/1e6:.1f} ms; "
                  f"GTK F8 release relative to stop {release_ms:.1f} ms; "
                  f"original PipeWire serial removed within 3 s: {evidence['source_gone']}", flush=True)
            print("PASS: desktop stop retired the input connection, capture reader, cached frame file and scoped "
                  "semantic handle; the idle host rejected both queued requests and released the seat lock", flush=True)
            verify_restore()
        finally:
            if child.poll() is None:
                child.terminate()


if __name__ == "__main__":
    if sys.argv[1] == "--client":
        client(Path(sys.argv[2]), "--busy" in sys.argv[3:])
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]), os.environ.get("DESKTOP_CONTROL_TEST_REVOKE") == "hold")
