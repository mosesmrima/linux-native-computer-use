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

from .element_actions import native_actions, perform_native, public_actions, visible_text  # noqa: E402
from .window_surfaces import app_surfaces, inline_popup_kind  # noqa: E402

# Offer whole-field replacement only when the complete old value fits the observation.
MAX_FIELD_CHARACTERS = 8192
WINDOW_ROLES = {Atspi.Role.FRAME, Atspi.Role.WINDOW, Atspi.Role.DIALOG}
MAIN_ELEMENTS = 192
SURFACE_ELEMENTS = 96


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


@dataclass(frozen=True)
class ObservedControl:
    ref: AccessibleRef
    action: str  # "element" for generic handles; "button"/"editable" kept for older callers
    original_text: str | None = None
    actions: frozenset = frozenset()

    def allows(self, action):
        return action == self.action or action in self.actions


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


def new_handle():
    # A handle never starts with "-", so shells and argument parsers cannot read it as an option.
    return "h" + secrets.token_hex(16)


class SemanticWindow:
    """Keep element handles bound to one exact accessible root and observation."""

    def __init__(self, app, window, *, check_authority=None):
        self.app = app
        self.window = window
        self.check_authority = check_authority
        self.observed = {}
        self.closed = False
        self._root_paths = {window.path}
        self._in_surface = False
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

    def _roots(self):
        """The approved window and its own open transient surfaces, as (root, surface kind or None)."""
        main = self._root()
        roots = [(main, None)] + [(found.node, found.kind) for found in app_surfaces(self.app, self.window.path)]
        self._root_paths = {node.path for node, _ in roots}
        return roots

    def _scoped(self):
        """Yield (node, depth, surface kind of its root or None) over every in-scope root."""
        for root, kind in self._roots():
            limit = MAIN_ELEMENTS if kind is None else SURFACE_ELEMENTS
            walk = elements(root, limit=limit, accept=self._same_provider)
            self._in_surface = kind is not None
            while True:
                try:
                    node, depth = next(walk)
                except StopIteration:
                    break
                except GLib.Error:
                    if kind is None:
                        raise
                    break  # a dialog or menu that closed while we read it is simply gone
                yield node, depth, kind if node.path == root.path else None

    def _actions_for(self, node):
        """Internal actions offered for this element (legacy "button"/"editable" included)."""
        actions = set(native_actions(node))
        if enabled_button(node):
            actions.add("button")
        if editable_field(node):
            actions.update({"editable", "clear"})
        return frozenset(actions)

    def _entry(self, node, depth, surface, observed):
        entry = {"name": node.get_name(), "role": node.get_role_name(), "depth": depth}
        if surface is not None:
            entry["surface"] = surface
        actions = self._actions_for(node)
        old = complete_field_text(node) if "editable" in actions else None
        if old is None:
            actions = actions - {"editable", "clear"}
        if actions:
            handle = new_handle()
            kind = "button" if "button" in actions else "editable" if "editable" in actions else "element"
            observed[handle] = ObservedControl(AccessibleRef.from_node(node), kind, old, actions)
            entry.update(handle=handle, actions=public_actions(actions))
            if "button" in actions:
                entry["button"] = handle
            if old is not None:
                entry.update(editable=handle, text=old)
        return entry

    def observe(self):
        self.observed.clear()
        observed = {}
        tree = []
        for node, depth, surface in self._scoped():
            try:
                tree.append(self._entry(node, depth, surface, observed))
            except GLib.Error:
                if not self._in_surface:
                    raise  # the approved window itself failed: report it
        self._check_open()
        self.observed = observed
        return tree

    def _same_provider(self, node):
        return (node.app is not None and node.app.bus_name == self.window.provider
                and (node.get_role() not in WINDOW_ROLES or node.path in self._root_paths)) and not protected_field(node)

    def _consume(self, handle, action):
        expected = self.observed.get(handle)
        if expected is None or not expected.allows(action):
            raise LookupError("Control handle is outside the current observation or does not support that action")
        self.observed.clear()
        for node, _, _ in self._scoped():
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

    def perform(self, handle, action, **params):
        """Run one element verb (click, toggle, select_option ...) on an observed handle."""
        node, _ = self._consume(handle, action)
        if action == "clear" and not editable_field(node):
            raise LookupError("The observed control is no longer an editable text field")
        return perform_native(node, action, params, self._check_open)

    def send_key(self, combo):
        raise NotImplementedError("key is not supported by the atspi adapter; select the window with the "
                                  "default (vercel) adapter")

    def open_surfaces(self):
        """Currently open dialogs, menus and popovers of the approved window (no handles issued)."""
        found = []
        for node, _, surface in self._scoped():
            kind = surface or inline_popup_kind(node)
            if kind is not None:
                found.append({"kind": kind, "name": node.get_name() or ""})
        return found

    def contains_text(self, text):
        needle = text.casefold()
        for node, _, _ in self._scoped():
            if needle in (node.get_name() or "").casefold() or needle in (visible_text(node) or "").casefold():
                return True
        return False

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
    from .element_actions import action_name

    indices = [index for index in range(action.get_n_actions())
               if action_name(action, index) in {"click", "activate", "press"}]
    if not indices:
        raise LookupError(f"The button {button.get_name()!r} does not expose activation")
    if require_unique and len(indices) != 1:
        raise LookupError("The button exposes multiple activation actions")
    if check_authority is not None:
        check_authority()
    if not action.do_action(indices[0]):
        raise RuntimeError(f"AT-SPI provider rejected the action on {button.get_name()!r}")
