"""Use Vercel's Linux accessibility actions within an approved AT-SPI window."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from gi.repository import Atspi

from . import key_policy
from .element_actions import VALUE_ROLES, check_value_range, native_actions, perform_native
from .semantics import (
    AccessibleRef, MAX_FIELD_CHARACTERS, SemanticWindow, activate_button_element,
    complete_field_text, editable_field, enabled_button,
)
from .vercel_verbs import NATIVE_FALLBACK_CODES, check_combo, refusal_message, vendor_actions, vendor_command


def agent_desktop_binary():
    return os.environ.get("DESKTOP_CONTROL_AGENT_DESKTOP") or shutil.which("agent-desktop")


class VendorRefusal(RuntimeError):
    """agent-desktop refused or failed an operation; the message says why in agent-readable words."""

    def __init__(self, command, code, detail=None):
        self.code = code
        super().__init__(refusal_message(command, code, detail))


def window_id_for(ref):
    # Linux agent-desktop v1.4.0 window_id.rs encodes this pair losslessly.
    # A bus name cannot contain '/', and a D-Bus path component cannot contain '-'.
    return f"w-{ref.provider[1:]}-{ref.path[1:].replace('/', '-')}"


def _delivery(data):
    disposition = data.get("disposition") if isinstance(data, dict) else None
    delivery = disposition.get("delivery") if isinstance(disposition, dict) else None
    return {"accepted": True, **({"delivery": delivery} if isinstance(delivery, str) else {})}


class VercelWindow(SemanticWindow):
    """Present host-owned handles for Vercel refs proven to belong to the selected root."""

    shortcut_loader = staticmethod(key_policy.gio_loader)

    def __init__(self, app, window, *, binary=None, check_authority=None):
        self.binary = binary or agent_desktop_binary()
        if not self.binary:
            raise FileNotFoundError("Install agent-desktop 1.4.0 or set DESKTOP_CONTROL_AGENT_DESKTOP")
        try:
            version = subprocess.run([self.binary, "--version"], capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("Timed out checking the installed agent-desktop version") from error
        if version.returncode or version.stdout.strip() != "agent-desktop 1.4.0":
            raise RuntimeError("The scoped Vercel adapter requires agent-desktop 1.4.0")
        self.refs = {}
        self.proven = {}
        self.native_roots = set()
        self._scoped_root = None
        self.state = None
        super().__init__(app, window, check_authority=check_authority)
        self.window_id = window_id_for(window)
        self.pid = app.get_process_id()
        self.qt = app.get_toolkit_name() == "Qt"

    def _call(self, *arguments, stdin=None):
        self._check_open()
        env = {**os.environ, "AGENT_DESKTOP_HOME": self.state.name}
        with subprocess.Popen([self.binary, *arguments], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 12
                data = stdin.encode() if stdin is not None else b""
                while True:
                    self._check_open()
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Timed out waiting for agent-desktop")
                    try:
                        out, _ = proc.communicate(input=data, timeout=.1)
                        break
                    except subprocess.TimeoutExpired:
                        data = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
        self._check_open()
        try:
            reply = json.loads(out)
        except (ValueError, UnicodeError) as error:
            raise RuntimeError("agent-desktop did not return a JSON response") from error
        if not reply.get("ok") or proc.returncode:
            error = reply.get("error") or {}
            raise VendorRefusal(arguments[0], str(error.get("code", "UNKNOWN")), error.get("message"))
        return reply["data"]

    def _proven_refs(self, snapshot, window=None):
        # v1.4.0 refmap.json records the full AT-SPI ancestry for each retained
        # element. An unknown schema, a menu ref, or a heuristic ref grants no action.
        # Never match controls by title, relative tree position, or accessible name.
        window = window or self.window
        window_id = window_id_for(window)
        sid = snapshot["snapshot_id"]
        if not isinstance(sid, str) or not re.fullmatch(r"s[a-z0-9]{1,32}", sid):
            raise RuntimeError("Unsupported agent-desktop snapshot ID")
        path = Path(self.state.name, "snapshots", sid, "refmap.json")
        entries = json.loads(path.read_bytes())["inner"]
        proven = {}
        for suffix, entry in entries.items():
            if not re.fullmatch(r"@e[0-9]+", suffix) or entry.get("source_window_id") != window_id:
                continue
            token = entry.get("retained_object")
            if not isinstance(token, str) or not token.startswith("token:atspi1:"):
                continue
            parts = token.removeprefix("token:atspi1:").split("|")
            if len(parts) != 6:
                continue
            guid, pid, owner, fingerprint, prefix, components = parts
            chain = components.split(",")
            if (not guid or not re.fullmatch(r"[0-9a-f]{16}", fingerprint)
                    or owner != window.provider or pid != str(self.pid)
                    or prefix + chain[0] != window.path):
                continue
            ref = AccessibleRef(owner, prefix + chain[-1])
            proven[ref] = (f"@{sid}:{suffix[1:]}", entry.get("available_actions", []))
        return proven

    def _snapshot(self, window):
        snapshot = self._call("snapshot", "--window-id", window_id_for(window), "--max-depth", "32")
        return self._proven_refs(snapshot, window)

    def observe(self):
        self.refs.clear()
        self.observed.clear()
        self.proven, self.native_roots = {}, set()
        roots = self._roots()
        if self.state:
            self.state.cleanup()
        self.state = tempfile.TemporaryDirectory(prefix="codex-window-refs-")
        self.proven.update(self._snapshot(self.window))
        for root, _kind in roots[1:]:
            surface = AccessibleRef.from_node(root)
            try:
                self.proven.update(self._snapshot(surface))
            except (RuntimeError, OSError, ValueError, KeyError):
                # agent-desktop cannot address this surface (for example a GTK 3 popup menu). Its
                # elements come from our own scoped traversal below; act on them natively.
                self.native_roots.add(surface.path)
        # Host-side traversal preserves the role, password and whole-field checks
        # of our native tools. An offered action always addresses a semantic object.
        tree = super().observe()
        for row in tree:
            handle = row.get("handle")
            if handle is not None:
                vendor_ref, _ = self.proven.get(self.observed[handle].ref, (None, ()))
                self.refs[handle] = vendor_ref
                row["action_backend"] = "vercel" if vendor_ref is not None else "atspi"
        self._check_open()
        return tree

    def _scoped(self):
        for node, depth, kind in super()._scoped():
            if depth == 0:
                self._scoped_root = node.path
            yield node, depth, kind

    def _actions_for(self, node):
        vendor_ref, available = self.proven.get(AccessibleRef.from_node(node), (None, ()))
        if vendor_ref is None:
            # Qt often publishes an AccessibleId instead of a retained Linux ref, and agent-desktop
            # cannot address every surface. Such a handle came directly from our own scoped
            # observation and dispatch re-checks that same object's membership. Never translate a
            # row to a vendor ref by name or index.
            native = self.qt or self._scoped_root in self.native_roots
            return super()._actions_for(node) if native else frozenset()
        actions = set(vendor_actions(available, value_role=node.get_role() in VALUE_ROLES))
        if "Click" in available and enabled_button(node):
            actions.add("button")
        if "SetValue" in available and editable_field(node):
            actions.update({"editable", "clear"})
        else:
            actions.discard("clear")
        # Scrolling is always native: agent-desktop scrolls with the physical pointer.
        actions.update(native_actions(node) & {"scroll"})
        return frozenset(actions)

    def _target(self, handle):
        if handle not in self.refs:
            raise LookupError("Control handle is outside the current Vercel observation")
        vendor_ref = self.refs[handle]
        self.refs.clear()
        return vendor_ref

    def press_button(self, handle):
        ref = self._target(handle)
        node, _ = self._consume(handle, "button")
        if not enabled_button(node):
            raise LookupError("The observed control is no longer an enabled button")
        if ref is None:
            return activate_button_element(node, require_unique=True, check_authority=self._check_open)
        return self._call("click", ref)

    def replace_text(self, handle, value):
        if not isinstance(value, str) or len(value) > MAX_FIELD_CHARACTERS or "\0" in value:
            raise ValueError(f"Supply text of at most {MAX_FIELD_CHARACTERS} characters without NUL")
        ref = self._target(handle)
        if ref is None:
            return super().replace_text(handle, value)
        node, expected = self._consume(handle, "editable")
        if not editable_field(node):
            raise LookupError("The observed control is no longer an editable text field")
        if complete_field_text(node) != expected.original_text:
            raise LookupError("Field changed since observation; read the current text before editing")
        return self._call("set-value", ref, "--stdin", stdin=value)

    def perform(self, handle, action, **params):
        ref = self._target(handle)
        node, _ = self._consume(handle, action)
        if action == "clear" and not editable_field(node):
            raise LookupError("The observed control is no longer an editable text field")
        if action == "set_value":
            check_value_range(node, float(params["value"]))
        native = ref is None or action == "scroll" or (action == "select_option" and params.get("value") is None)
        if native:
            return perform_native(node, action, params, self._check_open)
        arguments, stdin = vendor_command(action, ref, params)
        try:
            return _delivery(self._call(*arguments, stdin=stdin))
        except VendorRefusal as refusal:
            # A refusal before delivery that only says agent-desktop cannot map this control
            # (for example GTK tab lists) falls back to the same semantic AT-SPI call.
            if action != "select_option" or refusal.code not in NATIVE_FALLBACK_CODES:
                raise
        return {**perform_native(node, action, params, self._check_open), "action_backend": "atspi"}

    def _active_target(self):
        """The approved window or one of its surfaces, when it holds the keyboard focus."""
        for root, _kind in self._roots():
            root.clear_cache_single()
            if root.get_state_set().contains(Atspi.StateType.ACTIVE):
                return AccessibleRef.from_node(root)
        raise LookupError("key needs the approved window (or its dialog) to be the active window; "
                          "keys cannot be delivered to a background window. Ask the person to switch to it, "
                          "or use an element action instead")

    def send_key(self, combo):
        combo = check_combo(combo)
        key_policy.check_not_desktop_shortcut(combo, key_policy.desktop_shortcuts(self.shortcut_loader))
        target = self._active_target()
        data = self._call("press", combo, "--window-id", window_id_for(target))
        return {**_delivery(data), "key": combo}

    def close(self):
        super().close()
        self.refs.clear()
        if self.state:
            self.state.cleanup()
            self.state = None
