"""Read the AT-SPI tree a compositor bound to the selected Wayland surface."""
import os

from gi.repository import Gio, GLib

from .semantics import AccessibleRef, Atspi, SemanticWindow, application_for_pid
from .vercel_accessibility import VercelWindow, agent_desktop_binary


def bound_window(grant, identity):
    ref = AccessibleRef(*identity)
    address, = grant.bus.call_sync(
        "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None,
        GLib.VariantType.new("(s)"), Gio.DBusCallFlags.NONE, 2000, None).unpack()
    override = os.environ.get("AT_SPI_BUS_ADDRESS")
    if override and override != address:
        raise PermissionError("The accessibility client would use a different bus from the compositor")
    access = Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)
    try:
        pid, = access.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetConnectionUnixProcessID", GLib.Variant("(s)", (ref.provider,)),
            GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 2000, None).unpack()
        app = application_for_pid(pid, timeout=1, provider=ref.provider)
    finally:
        access.close_sync(None)

    def authorized():
        grant.require_open()
        if tuple(grant.call("AccessibleTarget")) != identity:
            raise PermissionError("The approved window's accessible root changed")

    authorized()
    adapter = VercelWindow if agent_desktop_binary() else SemanticWindow
    return adapter(app, ref, check_authority=authorized)


def button_point(scope, handle, image_size, client_rect):
    node = scope.consume_button(handle)
    root = scope._root()
    root_bounds = root.get_component_iface().get_extents(Atspi.CoordType.WINDOW)
    size = root_bounds.width, root_bounds.height
    origin = (0, 0)
    if size != image_size:
        if (client_rect is None or size != client_rect[2:] or
                not all(0 <= offset and offset + length <= limit
                        for offset, length, limit in zip(client_rect[:2], size, image_size, strict=False))):
            raise LookupError(f"Accessible bounds {size} disagree with capture {image_size} and client {client_rect}")
        origin = client_rect[:2]
    rect = node.get_component_iface().get_extents(Atspi.CoordType.WINDOW)
    if rect.width <= 0 or rect.height <= 0:
        raise LookupError("The observed button has no window-relative bounds")
    x, y = rect.x + rect.width // 2, rect.y + rect.height // 2
    hit = root.get_component_iface().get_accessible_at_point(x, y, Atspi.CoordType.WINDOW)
    for _ in range(32):
        if hit is None or hit.app is None or hit.app.bus_name != scope.window.provider:
            break
        if AccessibleRef.from_node(hit) == AccessibleRef.from_node(node):
            return origin[0] + x - root_bounds.x, origin[1] + y - root_bounds.y
        if AccessibleRef.from_node(hit) == scope.window:
            break
        hit = hit.get_parent()
    raise LookupError("The observed button is covered or its hit point changed")
