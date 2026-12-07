"""Revocable, session-bus-local authority for one Codex accessibility turn."""

import os
import re
import secrets
import sys
import time

from gi.repository import Gio, GLib

from .semantics import AccessibleRef, Atspi, top_level_windows


BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
PREFIX = "io.github.mosesmrima.NativeLinuxComputerUse.Window.w"
INTERFACE = "io.github.mosesmrima.NativeLinuxComputerUse.Window"
NOTIFICATIONS = "org.freedesktop.Notifications"
NOTIFICATION_PATH = "/org/freedesktop/Notifications"
OBJECT_INFO = Gio.DBusNodeInfo.new_for_xml(
    f'<node><interface name="{INTERFACE}"><method name="Stop"/></interface></node>'
).interfaces[0]


def _call(bus, owner, path, interface, method, signature=None, values=(), timeout=1500):
    params = GLib.Variant(signature, values) if signature else None
    return bus.call_sync(owner, path, interface, method, params, None,
                         Gio.DBusCallFlags.NO_AUTO_START, timeout, None).unpack()


def stop_window(session_id=None):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    names, = _call(bus, BUS, BUS_PATH, BUS, "ListNames")
    ids = sorted(name[len(PREFIX):] for name in names if name.startswith(PREFIX))
    if session_id is None:
        if len(ids) != 1:
            raise ValueError("Choose an active window session: " + (", ".join(ids) or "(none)"))
        session_id = ids[0]
    if not re.fullmatch("[a-f0-9]{16}", session_id) or session_id not in ids:
        raise LookupError("No active Codex window session with that ID")
    _call(bus, PREFIX + session_id, "/window/w" + session_id, INTERFACE, "Stop", timeout=10000)
    return {"stopped": session_id}


class WindowStopEndpoint:
    """Publish a revocation-only command on the login's session bus."""

    def __init__(self, bus, revoke):
        self.bus = bus
        self.revoke = revoke
        self.id = secrets.token_hex(8)
        self.name = PREFIX + self.id
        self.path = "/window/w" + self.id
        self.registration = 0
        self.owns_name = False

    def _stop(self, _bus, _sender, _path, _interface, _method, _args, invocation):
        try:
            self.revoke()
        except (GLib.Error, RuntimeError) as error:
            invocation.return_dbus_error(INTERFACE + ".StopFailed", str(error))
            return
        invocation.return_value(GLib.Variant("()", ()))

    def __enter__(self):
        self.registration = self.bus.register_object(self.path, OBJECT_INFO, self._stop, None, None)
        try:
            reply, = _call(self.bus, BUS, BUS_PATH, BUS, "RequestName", "(su)", (self.name, 4))
            if reply != 1:
                raise RuntimeError("Failed to acquire the window session name")
            self.owns_name = True
        except BaseException:
            self.close()
            raise
        print(f"Stop this window session with: codex-window stop {self.id}", file=sys.stderr, flush=True)
        return self

    def close(self):
        if self.registration:
            self.bus.unregister_object(self.registration)
            self.registration = 0
        if self.owns_name:
            if not self.bus.is_closed():
                _call(self.bus, BUS, BUS_PATH, BUS, "ReleaseName", "(s)", (self.name,))
            self.owns_name = False

    def __exit__(self, *_args):
        self.close()


class WindowAccessSession:
    """Keep Stop available while App Server waits for the model or idle tools."""

    def __init__(self, app, ref, *, visual=False):
        self.visual = visual
        self.app = app
        self.ref = ref
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.stopped = False
        self.next_root_check = 0
        self.notification = self.subscription = 0
        self.stop_endpoint = WindowStopEndpoint(self.bus, self.revoke)
        self.id = self.stop_endpoint.id
        self.access_bus = None
        self.destroy_listener = None

    def _watch_provider(self):
        addr = os.environ.get("AT_SPI_BUS_ADDRESS")
        if not addr:
            addr, = _call(self.bus, "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")
        self.access_bus = Gio.DBusConnection.new_for_address_sync(
            addr, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.access_bus.set_exit_on_close(False)
        self.access_bus.signal_subscribe(
            BUS, BUS, "NameOwnerChanged", BUS_PATH, self.ref.provider, Gio.DBusSignalFlags.NONE,
            lambda *_: self.revoke())
        pid, = _call(self.access_bus, BUS, BUS_PATH, BUS, "GetConnectionUnixProcessID", "(s)", (self.ref.provider,))
        if pid != self.app.get_process_id():
            raise PermissionError("The approved accessibility provider changed")
        self.destroy_listener = Atspi.EventListener.new(self._destroyed)
        if not self.destroy_listener.register_with_app("window:destroy", [], self.app):
            raise RuntimeError("Cannot observe the approved window's lifetime")

    def _destroyed(self, event, *_):
        if event.source is not None and AccessibleRef.from_node(event.source) == self.ref:
            self.revoke()

    def _live_root(self):
        for node in top_level_windows(self.app):
            if AccessibleRef.from_node(node) == self.ref:
                node.clear_cache_single()
                if not node.get_state_set().contains(Atspi.StateType.DEFUNCT):
                    return node
        self.revoke()
        raise PermissionError("The approved window closed")

    def revoke(self):
        self.stopped = True

    def require_open(self):
        context = GLib.MainContext.default()
        for _ in range(32):
            if not context.iteration(False):
                break
        if self.stopped or self.bus.is_closed() or self.access_bus is None or self.access_bus.is_closed():
            raise PermissionError("Window access ended")
        if time.monotonic() >= self.next_root_check:
            self._live_root()
            self.next_root_check = time.monotonic() + 0.25

    def _action(self, _bus, _sender, _path, _interface, _signal, args):
        if args.unpack() == (self.notification, "stop"):
            self.revoke()

    def notify_approved(self):
        title = self._live_root().get_name() or "the selected window"
        title = GLib.markup_escape_text(title)
        detail = (f"Codex can see, click and enter text in {title}." if self.visual else
                  f"Codex can read and operate controls in {title}.")
        try:
            owner, = _call(self.bus, BUS, BUS_PATH, BUS, "GetNameOwner", "(s)", (NOTIFICATIONS,))
            self.subscription = self.bus.signal_subscribe(
                owner, NOTIFICATIONS, "ActionInvoked", NOTIFICATION_PATH, None,
                Gio.DBusSignalFlags.NONE, self._action)
            self.notification_owner = owner
            self.notification, = _call(
                self.bus, owner, NOTIFICATION_PATH, NOTIFICATIONS, "Notify", "(susssasa{sv}i)",
                ("Codex", 0, "", "Codex has access to one window",
                 detail,
                 ["stop", "Stop window access"], {}, 0), timeout=800)
        except GLib.Error:
            pass  # A terminal Stop command also works on desktops without notifications.

    def __enter__(self):
        try:
            self._watch_provider()
            self._live_root()
            self.stop_endpoint.__enter__()
            if not self.visual:
                self.notify_approved()
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        self.revoke()
        if self.destroy_listener:
            try:
                self.destroy_listener.deregister("window:destroy")
            except GLib.Error:
                pass
            self.destroy_listener = None
        if self.access_bus and not self.access_bus.is_closed():
            self.access_bus.close_sync(None)
        self.access_bus = None
        if self.notification:
            try:
                _call(self.bus, self.notification_owner, NOTIFICATION_PATH, NOTIFICATIONS,
                      "CloseNotification", "(u)", (self.notification,), timeout=500)
            except GLib.Error:
                pass
            self.notification = 0
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.subscription = 0
        self.stop_endpoint.close()

    def __exit__(self, *_args):
        self.close()
