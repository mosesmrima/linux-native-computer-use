"""AT-SPI inspection and actions scoped to applications or exact window objects."""

import errno
import hashlib
import json
import os
import secrets
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib

# Offer whole-field replacement only when the complete old value fits the observation.
MAX_FIELD_CHARACTERS = 8192
WINDOW_ROLES = {Atspi.Role.FRAME, Atspi.Role.WINDOW, Atspi.Role.DIALOG}


@dataclass(frozen=True)
class AccessibleRef:
    provider: str
    path: str

    def __post_init__(self):
        if not (Gio.dbus_is_unique_name(self.provider) and GLib.Variant.is_object_path(self.path)):
            raise ValueError("Expected an AT-SPI unique bus name and object path")

    @classmethod
    def from_node(cls, node):
        return cls(node.app.bus_name, node.path)


@contextmanager
def window_writer(ref):
    # The AT-SPI provider name and path identify a root only within its bus lifetime.
    address = os.environ.get("AT_SPI_BUS_ADDRESS")
    if not address:
        session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        address, = session_bus.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None,
            GLib.VariantType.new("(s)"), Gio.DBusCallFlags.NONE, 2000, None).unpack()
    bus = Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)
    try:
        identity = [os.getuid(), bus.get_guid(), ref.provider, ref.path]
    finally:
        bus.close_sync(None)
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    with socket.socket(socket.AF_UNIX) as claim:
        try:
            claim.bind(b"\0native-wayland-window-" + digest.encode("ascii"))
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                raise RuntimeError("Another native controller is using this exact window") from error
            raise
        yield


def top_level_windows(app):
    app.clear_cache_single()
    for index in range(min(app.get_child_count(), 256)):
        child = app.get_child_at_index(index)
        if child is not None and child.get_role() in WINDOW_ROLES:
            yield child


def new_handle():
    """An unguessable single-use handle (128 bits). Hex, so it never starts with "-" like an option."""
    return secrets.token_hex(16)


@dataclass(frozen=True)
class ObservedControl:
    ref: AccessibleRef
    action: str
    original_text: str | None = None


def protected_field(node):
    role = node.get_role()
    if role == Atspi.Role.PASSWORD_TEXT:
        return True
    if role not in (Atspi.Role.ENTRY, Atspi.Role.TEXT):
        return False
    attrs = node.get_attributes() or {}
    return (any(str(attrs.get(k, "")).casefold() == "password"
                for k in ("text-input-type", "input-type", "type", "input-purpose"))
            or str(attrs.get("protected", "")).casefold() == "true")


def enabled_button(node):
    return (node.get_role() == Atspi.Role.PUSH_BUTTON
            and node.get_state_set().contains(Atspi.StateType.SENSITIVE))


def editable_field(node):
    if node.get_role() not in (Atspi.Role.ENTRY, Atspi.Role.TEXT) or protected_field(node):
        return False
    states = node.get_state_set()
    return (states.contains(Atspi.StateType.EDITABLE) and states.contains(Atspi.StateType.SENSITIVE)
            and node.get_editable_text_iface() is not None)


def complete_field_text(node):
    text = node.get_text_iface()
    if text is None:
        return None
    length = text.get_character_count()
    # GTK counts code points. Qt can count the UTF-16 units used by QString.
    if not 0 <= length <= MAX_FIELD_CHARACTERS * 2:
        return None
    value = Atspi.Text.get_text(text, 0, length)
    if not isinstance(value, str) or len(value) > MAX_FIELD_CHARACTERS:
        return None
    if length == len(value) or length == len(value.encode("utf-16-le")) // 2:
        return value
    return None


class SemanticWindow:
    """Keep element handles bound to one exact accessible root and observation."""

    def __init__(self, app, window, *, check_authority=None):
        self.app = app
        self.window = window
        self.check_authority = check_authority
        self.observed = {}
        self.closed = False
        self._root()

    def _check_open(self):
        if self.closed:
            raise LookupError("The semantic window is closed")
        if self.check_authority is not None:
            try:
                self.check_authority()
            except PermissionError:
                self.close()
                raise

    def _root(self):
        # Host loops can spend most of a turn waiting on model I/O. Deliver queued
        # AT-SPI invalidations before using cached names and child relationships.
        context = GLib.MainContext.default()
        for _ in range(32):
            if not context.iteration(False):
                break
        self._check_open()
        for candidate in top_level_windows(self.app):
            if AccessibleRef.from_node(candidate) == self.window:
                candidate.clear_cache_single()
                if not candidate.get_state_set().contains(Atspi.StateType.DEFUNCT):
                    return candidate
        self.close()
        raise LookupError("The selected accessible window no longer exists")

    def observe(self):
        self.observed.clear()
        observed = {}
        tree = []
        for node, depth in elements(self._root(), accept=self._same_provider):
            entry = {"name": node.get_name(), "role": node.get_role_name(), "depth": depth}
            if enabled_button(node):
                handle = new_handle()
                observed[handle] = ObservedControl(AccessibleRef.from_node(node), "button")
                entry["button"] = handle
            elif editable_field(node):
                old = complete_field_text(node)
                if old is not None:
                    handle = new_handle()
                    observed[handle] = ObservedControl(AccessibleRef.from_node(node), "editable", old)
                    entry.update(editable=handle, text=old)
            tree.append(entry)
        self._check_open()
        self.observed = observed
        return tree

    def _same_provider(self, node):
        return (node.app is not None and node.app.bus_name == self.window.provider
                and (node.get_role() not in WINDOW_ROLES or node.path == self.window.path)) and not protected_field(node)

    def _consume(self, handle, action):
        expected = self.observed.get(handle)
        if expected is None or expected.action != action:
            raise LookupError("Control handle is outside the current observation or has a different action")
        self.observed.clear()
        for node, _ in elements(self._root(), accept=self._same_provider):
            if AccessibleRef.from_node(node) == expected.ref:
                self._check_open()
                return node, expected
        raise LookupError("The observed control is no longer in the selected window")

    def consume_button(self, handle):
        node, _ = self._consume(handle, "button")
        if not enabled_button(node):
            raise LookupError("The observed control is no longer an enabled button")
        return node

    def press_button(self, handle):
        node = self.consume_button(handle)
        activate_button_element(node, check_authority=self._check_open)

    def replace_text(self, handle, value):
        if not isinstance(value, str) or len(value) > MAX_FIELD_CHARACTERS or "\0" in value:
            raise ValueError(f"Supply text of at most {MAX_FIELD_CHARACTERS} characters without NUL")
        node, observed = self._consume(handle, "editable")
        if not editable_field(node):
            raise LookupError("The observed control is no longer an editable text field")
        edit = node.get_editable_text_iface()
        if edit is None or complete_field_text(node) != observed.original_text:
            raise LookupError("Field changed since observation; read the current text before editing")
        self._check_open()
        if not edit.set_text_contents(value):
            raise RuntimeError("The application rejected text replacement")

    def close(self):
        self.observed.clear()
        self.closed = True


def applications_for_pid(pid, timeout=4, *, provider=None):
    """Resolve registered providers. A Qt app can also register a GTK theme bridge."""
    Atspi.set_timeout(1_000, 2_000)
    deadline = time.monotonic() + timeout
    while True:
        context = GLib.MainContext.default()
        for _ in range(32):
            if not context.iteration(False):
                break
        root = Atspi.get_desktop(0)
        found = []
        if root is not None:
            for index in range(root.get_child_count()):
                try:
                    app = root.get_child_at_index(index)
                    if (app is not None and app.get_process_id() == pid
                            and (provider is None or app.app.bus_name == provider)):
                        found.append(app)
                except GLib.Error:
                    continue
        if found:
            return found
        if time.monotonic() >= deadline:
            raise LookupError(f"No matching accessible provider registered for process {pid}")
        time.sleep(0.05)


def application_for_pid(pid, timeout=4, *, provider=None):
    apps = applications_for_pid(pid, timeout, provider=provider)
    if provider is None and len(apps) > 1:
        with_windows = [app for app in apps if next(top_level_windows(app), None) is not None]
        if len(with_windows) == 1:
            return with_windows[0]
        if len(with_windows) > 1:
            raise LookupError("Multiple providers expose windows for this process. Select an exact window.")
    return apps[0]


def elements(root, limit=192, depth_limit=24, *, accept=None):
    stack = [(root, 0)]
    remaining = limit
    while stack and remaining > 0:
        node, depth = stack.pop()
        if node is None or (accept is not None and not accept(node)):
            continue
        remaining -= 1
        yield node, depth
        if depth >= depth_limit or remaining <= len(stack):
            continue
        count = min(node.get_child_count(), remaining - len(stack))
        for index in range(count - 1, -1, -1):
            stack.append((node.get_child_at_index(index), depth + 1))


def snapshot(app):
    return [
        {"name": item.get_name(), "role": item.get_role_name(), "depth": depth}
        for item, depth in elements(app)
    ]


def activate_button(app, name):
    buttons = [node for node, _ in elements(app)
               if node.get_role() == Atspi.Role.PUSH_BUTTON and node.get_name() == name]
    if len(buttons) != 1:
        raise LookupError(f"Expected one accessible button named {name!r}, found {len(buttons)}")
    activate_button_element(buttons[0])


def activate_button_element(button, *, require_unique=False, check_authority=None):
    action = button.get_action_iface()
    if action is None:
        raise LookupError(f"The button {button.get_name()!r} does not expose actions")
    indices = [index for index in range(action.get_n_actions())
               if (action.get_action_name(index) or "").casefold() in {"click", "activate", "press"}]
    if not indices:
        raise LookupError(f"The button {button.get_name()!r} does not expose activation")
    if require_unique and len(indices) != 1:
        raise LookupError("The button exposes multiple activation actions")
    if check_authority is not None:
        check_authority()
    if not action.do_action(indices[0]):
        raise RuntimeError(f"AT-SPI provider rejected the action on {button.get_name()!r}")
