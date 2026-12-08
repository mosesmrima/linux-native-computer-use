"""The human's part on the private GNOME Wayland test desktop of tests/e2e_wayland.sh.

Switching windows and clicking in xdg-desktop-portal-gnome's Share Screen dialog go through the
test-only lw-e2e-human shell extension (a headless shell has no input devices of its own). The
dialog's window list exposes no usable accessibility action, so we find the row with AT-SPI and
click its centre: GTK 4 reports WINDOW coordinates relative to the window's frame, which the
extension reports in stage coordinates.
"""

from __future__ import annotations

import time

from gi.repository import Gio, GLib

from desktop_control.semantics import Atspi, application_for_pid, elements

GNOME_PORTAL = "org.freedesktop.impl.portal.desktop.gnome"
SHARE_DIALOG_TITLE = "Share Screen"
ROW_CLICK_SECONDS = 1.2
_PATH = "/org/example/NativeDesktopControl/E2eHuman"
_INTERFACE = "org.example.NativeDesktopControl.E2eHuman"


def _bus() -> Gio.DBusConnection:
    return Gio.bus_get_sync(Gio.BusType.SESSION)


def _shell(method: str, parameters: GLib.Variant | None = None) -> tuple:
    reply = _bus().call_sync("org.gnome.Shell", _PATH, _INTERFACE, method, parameters, None,
                             Gio.DBusCallFlags.NONE, 5_000, None)
    return reply.unpack() if reply is not None else ()


def bus_owner_pid(name: str) -> int:
    reply = _bus().call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                             "GetConnectionUnixProcessID", GLib.Variant("(s)", (name,)),
                             GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 1_000, None)
    return reply.unpack()[0]


def focused_process() -> int:
    return _shell("FocusedProcess")[0]


def focus_window_of(pid: int, title: str = "") -> None:
    """Act as the person switching to a window of this process."""
    _shell("FocusWindowOfProcess", GLib.Variant("(us)", (pid, title)))


def focus_nothing() -> None:
    """Act as the person clicking the empty desktop: no window keeps the keyboard focus."""
    _shell("FocusNothing")


def frame_rect(pid: int, title: str = "") -> tuple[int, int, int, int]:
    """(x, y, width, height) of a window's frame; pid 0 finds the uniquely titled window."""
    return _shell("FrameRect", GLib.Variant("(us)", (pid, title)))


def click_element(pid: int, window_title: str, node: Atspi.Accessible) -> None:
    frame_x, frame_y, _w, _h = frame_rect(pid, window_title)
    box = node.get_extents(Atspi.CoordType.WINDOW)
    if box.width <= 0 or box.height <= 0:
        raise LookupError(f"{node.get_name()!r} has no on-screen extents")
    _shell("Click", GLib.Variant("(dd)", (frame_x + box.x + box.width / 2, frame_y + box.y + box.height / 2)))


def _find(app: Atspi.Accessible, role: Atspi.Role, name: str) -> list[Atspi.Accessible]:
    return [node for node, _ in elements(app, limit=4096) if node.get_role() == role and node.get_name() == name]


def _sensitive(node: Atspi.Accessible) -> bool:
    return node.get_state_set().contains(Atspi.StateType.SENSITIVE)


def _closes(button: Atspi.Accessible, timeout: float = ROW_CLICK_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            button.clear_cache_single()
            if not button.get_state_set().contains(Atspi.StateType.SHOWING):
                return True
        except GLib.Error:
            return True  # the dialog is gone
        time.sleep(0.1)
    return False


def share_in_portal(window_label: str, *, button: str = "Share", timeout: float = 25) -> None:
    """Pick window_label in the GNOME ScreenCast dialog, then press Share, as the person would."""
    deadline = time.monotonic() + timeout
    last_row_click = 0.0
    while time.monotonic() < deadline:
        try:
            pid = bus_owner_pid(GNOME_PORTAL)
            dialog = application_for_pid(pid, timeout=1)
            dialog.clear_cache_single()
            share = [node for node in _find(dialog, Atspi.Role.PUSH_BUTTON, button) if _sensitive(node)]
            if len(share) == 1:
                # Like the row, the button may swallow the dialog's first click: retry until it closes.
                click_element(0, SHARE_DIALOG_TITLE, share[0])
                if _closes(share[0]):
                    return
                continue
            rows = _find(dialog, Atspi.Role.LIST_ITEM, window_label)
            # The dialog's first click may only focus the row; click again (a click toggles the row,
            # so only after the last one had time to enable Share).
            if len(rows) == 1 and time.monotonic() - last_row_click > ROW_CLICK_SECONDS:
                click_element(0, SHARE_DIALOG_TITLE, rows[0])
                last_row_click = time.monotonic()
        except (GLib.Error, LookupError, RuntimeError):
            pass
        time.sleep(0.3)
    raise RuntimeError(f"The portal's Share Screen dialog did not let the test share {window_label!r}")
