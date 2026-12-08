"""Client for a combined XDG RemoteDesktop and ScreenCast session."""

import math
import secrets
from contextlib import ExitStack

from gi.repository import Gio, GLib

BUS = "org.freedesktop.portal.Desktop"
DESKTOP = "/org/freedesktop/portal/desktop"
REMOTE = "org.freedesktop.portal.RemoteDesktop"
CAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"
MONITOR = 1
WINDOW = 2


class PortalError(RuntimeError):
    pass


def token():
    return "desktop_control_" + secrets.token_hex(16)


class DesktopPortal:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")

    def properties(self, interface):
        return self.bus.call_sync(
            BUS, DESKTOP, "org.freedesktop.DBus.Properties", "GetAll",
            GLib.Variant("(s)", (interface,)), GLib.VariantType.new("(a{sv})"),
            Gio.DBusCallFlags.NONE, 3_000, None,
        ).unpack()[0]

    def request(self, interface, method, signature, *args, options=None, timeout=120):
        request_token = token()
        path = f"{DESKTOP}/request/{self.sender}/{request_token}"
        values = {**(options or {}), "handle_token": GLib.Variant("s", request_token)}
        loop = GLib.MainLoop()
        response = []

        def on_response(_bus, _sender, _path, _interface, _signal, parameters):
            response.append(parameters.unpack())
            loop.quit()

        def on_timeout():
            response.append((None, {}))
            loop.quit()
            return GLib.SOURCE_REMOVE

        subscription = self.bus.signal_subscribe(
            BUS, REQUEST, "Response", path, None, Gio.DBusSignalFlags.NONE,
            on_response,
        )
        timer = GLib.timeout_add_seconds(timeout, on_timeout)
        try:
            result = self.bus.call_sync(
                BUS, DESKTOP, interface, method,
                GLib.Variant(signature, (*args, values)), GLib.VariantType.new("(o)"),
                Gio.DBusCallFlags.NONE, 5_000, None,
            )
            actual_path = result.unpack()[0]
            if actual_path != path:
                self.bus.call(
                    BUS, actual_path, REQUEST, "Close", None, None,
                    Gio.DBusCallFlags.NONE, 1_000, None, None,
                )
                raise PortalError(f"{method} returned an unexpected request handle")
            if not response:
                loop.run()
            code, result = response[0]
            if code is None:
                self.bus.call(
                    BUS, path, REQUEST, "Close", None, None,
                    Gio.DBusCallFlags.NONE, 1_000, None, None,
                )
                raise PortalError(f"{method} timed out")
            if code != 0:
                raise PortalError(f"{method} {'cancelled or denied' if code == 1 else 'failed'} ({code})")
            return result
        finally:
            if not response or response[0][0] is not None:
                GLib.source_remove(timer)
            self.bus.signal_unsubscribe(subscription)

    def _create_session(self, interface):
        response = self.request(
            interface, "CreateSession", "(a{sv})",
            options={"session_handle_token": GLib.Variant("s", token())},
        )
        return ControlSession(self.bus, response["session_handle"])

    def _select_sources(self, session, source_types, extra=None):
        self.request(
            CAST, "SelectSources", "(oa{sv})", session.path,
            options={"types": GLib.Variant("u", source_types), "multiple": GLib.Variant("b", False), **(extra or {})},
        )

    def start_capture(self, *, source_type=WINDOW, prompt_timeout=120, persist_mode=0, restore_token=None):
        """Open an observation-only grant and require exactly the selected source type.

        ``persist_mode`` 1 lets the portal remember the choice while this process runs; a
        ``restore_token`` from an earlier grant reopens it without asking again where supported.
        """
        if source_type not in (MONITOR, WINDOW):
            raise ValueError("Select a window or monitor capture")
        extra = {"persist_mode": GLib.Variant("u", persist_mode)} if persist_mode else {}
        if restore_token:
            extra["restore_token"] = GLib.Variant("s", restore_token)
        session = self._create_session(CAST)
        try:
            self._select_sources(session, source_type, extra)
            session.grant = self.request(CAST, "Start", "(osa{sv})", session.path, "", timeout=prompt_timeout)
            session.require_stream(source_type=source_type)
            return session
        except BaseException:
            session.close()
            raise

    def start(self, *, devices=3, sources=MONITOR, persistent=False, restore_token=None, prompt_timeout=120):
        if restore_token and not persistent:
            raise ValueError("Restoration requires persistent mode")
        session = self._create_session(REMOTE)
        try:
            device_options = {"types": GLib.Variant("u", devices)}
            if persistent:
                device_options["persist_mode"] = GLib.Variant("u", 2)
            if restore_token:
                device_options["restore_token"] = GLib.Variant("s", restore_token)
            self.request(REMOTE, "SelectDevices", "(oa{sv})", session.path, options=device_options)
            if sources is not None:
                self._select_sources(session, sources)
            session.grant = self.request(REMOTE, "Start", "(osa{sv})", session.path, "", timeout=prompt_timeout)
            if sources == WINDOW:
                session.require_stream(source_type=WINDOW)
            return session
        except BaseException:
            session.close()
            raise


class ControlSession:
    def __init__(self, bus, path):
        self.bus, self.path = bus, path
        self.grant = {}
        self.closed = False
        self.input_transport = None
        self._cleanup = {}
        self.subscription = bus.signal_subscribe(
            BUS, SESSION, "Closed", path, None, Gio.DBusSignalFlags.NONE,
            self._on_closed,
        )

    def on_close(self, callback):
        """Attach a local resource to this grant. Return an unsubscribe function."""
        if self.closed:
            callback()
            return lambda: None
        key = object()
        self._cleanup[key] = callback
        return lambda: self._cleanup.pop(key, None)

    def _on_closed(self, *_args):
        if self.closed:
            return
        self.closed = True
        callbacks, self._cleanup = self._cleanup, {}
        with ExitStack() as cleanup:
            for callback in callbacks.values():
                cleanup.callback(callback)

    def _require_open(self):
        context = GLib.MainContext.default()
        for _ in range(16):
            if not context.iteration(False):
                break
        if self.closed:
            raise PortalError("Desktop session is closed")

    def wait(self, seconds):
        """Wait out a gesture interval while still dispatching desktop revocation."""
        self._require_open()
        if seconds <= 0:
            return
        loop = GLib.MainLoop()
        unsubscribe = self.on_close(loop.quit)

        def done(*_args):
            loop.quit()
            return GLib.SOURCE_REMOVE

        source = GLib.timeout_source_new(math.ceil(seconds * 1000))
        source.set_callback(done)
        source.attach(loop.get_context())
        try:
            loop.run()
        finally:
            source.destroy()
            unsubscribe()
        self._require_open()

    def _fd(self, interface, method):
        self._require_open()
        result, fds = self.bus.call_with_unix_fd_list_sync(
            BUS, DESKTOP, interface, method,
            GLib.Variant("(oa{sv})", (self.path, {})), GLib.VariantType.new("(h)"),
            Gio.DBusCallFlags.NONE, 5_000, None, None,
        )
        return fds.get(result.unpack()[0])

    def open_pipewire(self):
        return self._fd(CAST, "OpenPipeWireRemote")

    def require_stream(self, *, source_type):
        self._require_open()
        streams = self.grant.get("streams", [])
        if len(streams) != 1:
            raise PortalError(f"Expected one consented capture stream, got {len(streams)}")
        stream = streams[0]
        reported_type = stream[1].get("source_type")
        if reported_type != source_type:
            raise PortalError(f"Requested source type {source_type}, but the portal reported {reported_type!r}")
        return stream

    def connect_eis(self):
        if self.input_transport is not None:
            raise PortalError("This session already selected an input transport")
        fd = self._fd(REMOTE, "ConnectToEIS")
        self.input_transport = "eis"
        return fd

    def notify_input(self, method, signature, *args):
        self._require_open()
        if self.input_transport == "eis":
            raise PortalError("D-Bus input is unavailable after connecting EIS")
        self.bus.call_sync(
            BUS, DESKTOP, REMOTE, method, GLib.Variant(signature, (self.path, {}, *args)),
            GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 3_000, None,
        )
        self.input_transport = "dbus"

    def close(self):
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.subscription = 0
        if self.closed:
            return
        try:
            self.bus.call_sync(
                BUS, self.path, SESSION, "Close", None, GLib.VariantType.new("()"),
                Gio.DBusCallFlags.NONE, 3_000, None,
            )
        except GLib.Error as error:
            if Gio.DBusError.get_remote_error(error) not in (
                "org.freedesktop.DBus.Error.UnknownObject",
                "org.freedesktop.DBus.Error.UnknownMethod",
            ):
                raise
        finally:
            self._on_closed()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
