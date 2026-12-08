"""A tray indicator that stays visible while an agent holds a window grant.

The session daemon exports a StatusNotifierItem (``org.kde.StatusNotifierItem``) with a
``com.canonical.dbusmenu`` menu, using Gio D-Bus only. KDE Plasma shows it natively and Ubuntu's
GNOME shows it through the AppIndicator extension. Its menu offers "Stop agent access", which
revokes the grant exactly like ``codex-window stop``. Without a ``StatusNotifierWatcher`` the item
stays exported but unseen (it registers if a watcher appears later) and the desktop notification,
which is always sent, remains the visible signal.

The window title is untrusted window content: it is reduced to plain single-line text, markup is
escaped for the tooltip and underscores are doubled so they are not menu mnemonics. Revocation
only narrows access, so any session-bus peer may trigger Stop, as with the existing endpoint.
"""

from __future__ import annotations

import itertools
import os
import sys
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

from gi.repository import Gio, GLib

BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
PROPERTIES = "org.freedesktop.DBus.Properties"
WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_INTERFACE = "org.kde.StatusNotifierItem"
MENU_INTERFACE = "com.canonical.dbusmenu"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
ERROR = "io.github.mosesmrima.NativeLinuxComputerUse.Indicator"
ICON = "input-mouse"
MAX_TEXT = 80
REGISTER_TIMEOUT_MS = 1500
ROOT_ITEM, STOP_ITEM, SEPARATOR_ITEM, SESSION_ITEM = 0, 1, 2, 3
STOP_LABEL = "Stop agent access"
_names = itertools.count(1)

INTROSPECTION = Gio.DBusNodeInfo.new_for_xml(f"""<node>
<interface name="{ITEM_INTERFACE}">
  <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
  <property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
  <property name="IconPixmap" type="a(iiay)" access="read"/>
  <property name="OverlayIconName" type="s" access="read"/>
  <property name="AttentionIconName" type="s" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewToolTip"/>
  <signal name="NewStatus"><arg type="s"/></signal>
</interface>
<interface name="{MENU_INTERFACE}">
  <property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/>
    <arg type="as" direction="in"/><arg type="u" direction="out"/><arg type="(ia{{sv}}av)" direction="out"/></method>
  <method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
    <arg type="a(ia{{sv}})" direction="out"/></method>
  <method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/>
    <arg type="v" direction="out"/></method>
  <method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/>
    <arg type="v" direction="in"/><arg type="u" direction="in"/></method>
  <method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
  <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/>
    <arg type="ai" direction="out"/></method>
  <signal name="ItemsPropertiesUpdated"><arg type="a(ia{{sv}})"/><arg type="a(ias)"/></signal>
  <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface>
</node>""")
ITEM_INFO, MENU_INFO = INTROSPECTION.interfaces


def plain_label(text: str) -> str:
    """Single-line printable text, at most MAX_TEXT characters."""
    cleaned = "".join(char if char.isprintable() else " " for char in text)
    collapsed = " ".join(cleaned.split())
    return collapsed if len(collapsed) <= MAX_TEXT else collapsed[:MAX_TEXT - 1] + "…"


def menu_label(text: str) -> str:
    return plain_label(text).replace("_", "__")


@dataclass(frozen=True)
class IndicatorInfo:
    session_id: str
    title: str
    application: str

    @property
    def headline(self) -> str:
        return f"Agent controlling {plain_label(self.title)} ({plain_label(self.application)})"


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _call(bus: Any, owner: str, path: str, interface: str, method: str, signature: str | None = None,
          values: tuple = (), timeout: int = 1500) -> tuple:
    params = GLib.Variant(signature, values) if signature else None
    return bus.call_sync(owner, path, interface, method, params, None,
                         Gio.DBusCallFlags.NO_AUTO_START, timeout, None).unpack()


def _call_serving(bus: Any, owner: str, path: str, interface: str, method: str, signature: str,
                  values: tuple, timeout: int) -> tuple:
    """Call a peer while still answering calls to our own objects.

    A watcher may read the item's properties before it replies to the registration. A blocking
    ``call_sync`` would leave those reads unanswered until the timeout, so the default main context,
    where our objects are dispatched, keeps running until the reply or a hard deadline.
    """
    outcome: list[Any] = []
    bus.call(owner, path, interface, method, GLib.Variant(signature, values), None,
             Gio.DBusCallFlags.NO_AUTO_START, timeout, None, lambda _bus, result: outcome.append(result))
    expired: list[bool] = []
    deadline = GLib.timeout_add(timeout + 500, lambda: expired.append(True) or GLib.SOURCE_REMOVE)
    context = GLib.MainContext.default()
    try:
        while not outcome and not expired:
            context.iteration(True)
    finally:
        if not expired:
            GLib.source_remove(deadline)
    if not outcome:
        raise GLib.Error(f"No reply to {method}")
    return bus.call_finish(outcome[0]).unpack()


class StatusIndicator:
    """Export the tray item and its menu for one grant; ``close`` removes every trace."""

    def __init__(self, bus: Any, info: IndicatorInfo, on_stop: Callable[[], None]):
        self.bus = bus
        self.info = info
        self.on_stop = on_stop
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-{next(_names)}"
        self.registrations: list[int] = []
        self.subscription = 0
        self.owns_name = False
        self.shown = False

    # -- content -------------------------------------------------------------------------------

    def tooltip_text(self) -> tuple[str, str]:
        title = GLib.markup_escape_text(self.info.headline)
        return title, f"Session {self.info.session_id}. Use the menu to stop agent access."

    def _menu_items(self) -> dict[int, dict[str, GLib.Variant]]:
        return {
            ROOT_ITEM: {"children-display": GLib.Variant("s", "submenu")},
            STOP_ITEM: {"label": GLib.Variant("s", STOP_LABEL)},
            SEPARATOR_ITEM: {"type": GLib.Variant("s", "separator")},
            SESSION_ITEM: {"label": GLib.Variant("s", menu_label(f"Session {self.info.session_id}")),
                           "enabled": GLib.Variant("b", False)},
        }

    def _item_properties(self) -> dict[str, GLib.Variant]:
        title, body = self.tooltip_text()
        return {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "linux-native-computer-use"),
            "Title": GLib.Variant("s", self.info.headline),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", ICON),
            "IconPixmap": GLib.Variant("a(iiay)", []),
            "OverlayIconName": GLib.Variant("s", ""),
            "AttentionIconName": GLib.Variant("s", ""),
            "IconThemePath": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (ICON, [], title, body)),
            "ItemIsMenu": GLib.Variant("b", True),
            "Menu": GLib.Variant("o", MENU_PATH),
        }

    def _menu_properties(self) -> dict[str, GLib.Variant]:
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}

    def _node(self, item_id: int, names: list[str]) -> tuple:
        items = self._menu_items()
        props = {key: value for key, value in items[item_id].items() if not names or key in names}
        children = [GLib.Variant("(ia{sv}av)", self._node(child, names))
                    for child in items if child != ROOT_ITEM] if item_id == ROOT_ITEM else []
        return item_id, props, children

    # -- D-Bus dispatch ------------------------------------------------------------------------

    def _properties_call(self, values: dict[str, GLib.Variant], method: str, args: tuple,
                         invocation: Any) -> None:
        if method == "GetAll":
            invocation.return_value(GLib.Variant("(a{sv})", (values,)))
        elif method == "Get" and args[1] in values:
            invocation.return_value(GLib.Variant("(v)", (values[args[1]],)))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "Unsupported property call")

    def _item_call(self, _bus: Any, _sender: str, _path: str, interface: str, method: str,
                   params: GLib.Variant, invocation: Any) -> None:
        if interface == PROPERTIES:
            self._properties_call(self._item_properties(), method, params.unpack(), invocation)
        else:  # Activate, SecondaryActivate, ContextMenu, Scroll: the menu is the only control.
            invocation.return_value(GLib.Variant("()", ()))

    def _menu_call(self, _bus: Any, _sender: str, _path: str, interface: str, method: str,
                   params: GLib.Variant, invocation: Any) -> None:
        args = params.unpack()
        if interface == PROPERTIES:
            self._properties_call(self._menu_properties(), method, args, invocation)
            return
        handler = getattr(self, f"_menu_{method}", None)
        if handler is None:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
            return
        try:
            invocation.return_value(handler(*args))
        except LookupError as error:
            invocation.return_dbus_error(f"{ERROR}.UnknownItem", str(error))
        except Exception as error:  # noqa: BLE001 - an unanswered call would hang the tray host
            invocation.return_dbus_error(f"{ERROR}.StopFailed", str(error) or type(error).__name__)

    def _require_item(self, item_id: int) -> dict[str, GLib.Variant]:
        items = self._menu_items()
        if item_id not in items:
            raise LookupError(f"No menu item {item_id}")
        return items[item_id]

    def _menu_GetLayout(self, parent: int, _depth: int, names: list[str]) -> GLib.Variant:
        self._require_item(parent)
        return GLib.Variant("(u(ia{sv}av))", (1, self._node(parent, names)))

    def _menu_GetGroupProperties(self, ids: list[int], names: list[str]) -> GLib.Variant:
        items = self._menu_items()
        found = [(item_id, {key: value for key, value in items[item_id].items() if not names or key in names})
                 for item_id in ids if item_id in items]
        return GLib.Variant("(a(ia{sv}))", (found,))

    def _menu_GetProperty(self, item_id: int, name: str) -> GLib.Variant:
        props = self._require_item(item_id)
        if name not in props:
            raise LookupError(f"Menu item {item_id} has no property {name}")
        return GLib.Variant("(v)", (props[name],))

    def _menu_Event(self, item_id: int, event: str, _data: Any, _timestamp: int) -> GLib.Variant:
        self._require_item(item_id)
        if item_id == STOP_ITEM and event == "clicked":
            _log("Agent access stopped from the tray indicator")
            self.on_stop()
        return GLib.Variant("()", ())

    def _menu_EventGroup(self, events: list[tuple]) -> GLib.Variant:
        items = self._menu_items()
        for item_id, event, data, timestamp in events:
            if item_id in items:
                self._menu_Event(item_id, event, data, timestamp)
        return GLib.Variant("(ai)", ([event[0] for event in events if event[0] not in items],))

    def _menu_AboutToShow(self, item_id: int) -> GLib.Variant:
        self._require_item(item_id)
        return GLib.Variant("(b)", (False,))

    def _menu_AboutToShowGroup(self, ids: list[int]) -> GLib.Variant:
        items = self._menu_items()
        return GLib.Variant("(aiai)", ([], [item_id for item_id in ids if item_id not in items]))

    # -- lifecycle -----------------------------------------------------------------------------

    def _register_with_watcher(self) -> bool:
        try:
            _call_serving(self.bus, WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem", "(s)",
                          (self.name,), REGISTER_TIMEOUT_MS)
        except GLib.Error:
            return False  # No tray on this desktop: the notification is the visible signal.
        return True

    def _watcher_changed(self, _bus: Any, _sender: str, _path: str, _interface: str, _signal: str,
                         args: GLib.Variant) -> None:
        _name, _old, new = args.unpack()
        self.shown = bool(new) and self._register_with_watcher()

    def __enter__(self) -> StatusIndicator:
        try:
            # Property calls reach the method handlers because no get_property callback is given.
            self.registrations.append(self.bus.register_object(ITEM_PATH, ITEM_INFO, self._item_call, None, None))
            self.registrations.append(self.bus.register_object(MENU_PATH, MENU_INFO, self._menu_call, None, None))
            reply, = _call(self.bus, BUS, BUS_PATH, BUS, "RequestName", "(su)", (self.name, 4))
            if reply != 1:
                raise RuntimeError("Failed to acquire the tray indicator name")
            self.owns_name = True
            self.subscription = self.bus.signal_subscribe(
                BUS, BUS, "NameOwnerChanged", BUS_PATH, WATCHER, Gio.DBusSignalFlags.NONE, self._watcher_changed)
            self.shown = self._register_with_watcher()
        except BaseException:
            self.close()
            raise
        return self

    def close(self) -> None:
        self.shown = False
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.subscription = 0
        while self.registrations:
            self.bus.unregister_object(self.registrations.pop())
        if self.owns_name:
            self.owns_name = False
            if not self.bus.is_closed():
                try:  # Releasing the name is what makes the watcher drop the item.
                    _call(self.bus, BUS, BUS_PATH, BUS, "ReleaseName", "(s)", (self.name,))
                except GLib.Error as error:
                    _log(f"Could not release the tray indicator name: {error.message}")

    def __exit__(self, *_args: object) -> None:
        self.close()


def attach_indicator(resources: ExitStack, bus: Any, description: dict[str, Any],
                     revoke: Callable[[], None]) -> bool:
    """Show the tray indicator for a grant and close it with ``resources``. True if a tray shows it."""
    info = IndicatorInfo(description["session_id"], description.get("title", ""),
                         description.get("application", ""))
    try:
        indicator = StatusIndicator(bus, info, revoke).__enter__()
    except Exception as error:  # noqa: BLE001 - the indicator is optional; the grant must not fail
        _log(f"Tray indicator unavailable: {error}")
        return False
    resources.callback(indicator.close)
    return indicator.shown
