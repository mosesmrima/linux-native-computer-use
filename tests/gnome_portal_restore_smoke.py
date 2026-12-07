"""Restore and revoke a keyboard grant using the GNOME portal on a private bus."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.portal import DesktopPortal, PortalError
from desktop_control.semantics import Atspi, activate_button, application_for_pid, elements, snapshot

BACKEND = "org.freedesktop.impl.portal.desktop.gnome"
STORE = "org.freedesktop.impl.portal.PermissionStore"


def wait_for_dialog():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            result = bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "GetConnectionUnixProcessID", GLib.Variant("(s)", (BACKEND,)),
                GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 1_000, None,
            )
            app = application_for_pid(result.unpack()[0], timeout=0.5)
            if any(node["name"] == "Remote Desktop" for node in snapshot(app)):
                return app
        except (GLib.Error, LookupError):
            pass
        time.sleep(0.05)
    raise RuntimeError("The isolated GNOME portal did not show a consent dialog")


def request_grant(restore_token):
    try:
        with DesktopPortal().start(
            devices=1, sources=None, persistent=True, restore_token=restore_token, prompt_timeout=12,
        ) as session:
            restore = session.grant.get("restore_token")
            if not restore or not session.grant.get("devices", 0) & 1:
                raise RuntimeError("Portal did not return a persistent keyboard grant")
            print(json.dumps({"token": restore}), flush=True)
    except PortalError as error:
        if str(error) != "Start timed out":
            raise
        print(json.dumps({"prompt_required": True}), flush=True)


def enable_keyboard(dialog):
    controls = []
    for node, _ in elements(dialog):
        action = node.get_action_iface()
        if action is None:
            continue
        name, role = node.get_name(), node.get_role_name()
        actions = [action.get_action_name(index) for index in range(action.get_n_actions())]
        controls.append((name, role, actions))
        if name != "Allow Remote Interaction" and not (not name and role in {"switch", "toggle button"}):
            continue
        if node.get_state_set().contains(Atspi.StateType.CHECKED):
            return
        for index, action_name in enumerate(actions):
            if action_name in {"toggle", "activate", "click", "switch.activate"} and action.do_action(index):
                return
    raise RuntimeError(f"The test user cannot enable keyboard sharing: {controls}")


def run():
    # The user simulator only ever sees the GNOME process started by the lab.
    # Never operate the current desktop's permission prompt.
    fixture = Path(sys.argv[1])
    if Path(os.environ["XDG_RUNTIME_DIR"]) != fixture / "runtime":
        raise RuntimeError("This test requires its own runtime directory")
    if Path(os.environ["XDG_DATA_HOME"]) != fixture / "data":
        raise RuntimeError("This test requires its own portal permission store")
    shell_pid = int(sys.argv[2])
    cmdline = Path(f"/proc/{shell_pid}/cmdline").read_bytes().split(b"\0")
    if b"--headless" not in cmdline or b"--wayland-display=wayland-desktop-control" not in cmdline:
        raise RuntimeError("This test requires a private headless GNOME Shell")

    command = [sys.executable, __file__, "--request"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as first:
        try:
            first.stdin.close()
            first.stdin = None
            dialog = wait_for_dialog()
            enable_keyboard(dialog)
            activate_button(dialog, "Share")
            output, _ = first.communicate(timeout=16)
        finally:
            if first.poll() is None:
                first.terminate()
    grant = json.loads(output.strip())
    if first.returncode != 0 or "token" not in grant:
        raise RuntimeError("Test user approval did not produce an initial restore token")
    first_token = grant["token"]
    print("PASS: isolated GNOME portal issued a retained keyboard grant", flush=True)

    def following_request(restore_token):
        result = subprocess.run(command, input=restore_token, capture_output=True, text=True, timeout=18)
        if result.returncode != 0:
            raise RuntimeError("Restoration subprocess failed")
        return json.loads(result.stdout.strip())

    start = time.monotonic()
    restored = following_request(first_token)
    duration = time.monotonic() - start
    if "token" not in restored:
        raise RuntimeError("New client could not restore the retained keyboard grant")
    second_token = restored["token"]
    print(f"PASS: new client restored keyboard authority in {duration:.2f}s "
          f"(token {'rotated' if second_token != first_token else 'reused by this portal version'})", flush=True)

    Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
        STORE, "/org/freedesktop/impl/portal/PermissionStore", STORE, "Delete",
        GLib.Variant("(ss)", ("remote-desktop", second_token)), GLib.VariantType.new("()"),
        Gio.DBusCallFlags.NONE, 3_000, None,
    )
    if not following_request(second_token).get("prompt_required"):
        raise RuntimeError("Deleted grant restored without fresh consent")
    print("PASS: deleting the isolated grant forced a fresh consent prompt", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--request"]:
        request_grant(sys.stdin.read().strip() or None)
    else:
        run()
