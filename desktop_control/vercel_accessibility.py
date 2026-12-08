"""Use Vercel's Linux accessibility actions within an approved AT-SPI window."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .semantics import (
    AccessibleRef, MAX_FIELD_CHARACTERS, SemanticWindow, activate_button_element,
    complete_field_text, editable_field, enabled_button,
)


def agent_desktop_binary():
    return os.environ.get("DESKTOP_CONTROL_AGENT_DESKTOP") or shutil.which("agent-desktop")


class VercelWindow(SemanticWindow):
    """Present host-owned handles for Vercel refs proven to belong to the selected root."""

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
        self.state = None
        super().__init__(app, window, check_authority=check_authority)
        # Linux agent-desktop v1.4.0 window_id.rs encodes this pair losslessly.
        # A bus name cannot contain '/', and a D-Bus path component cannot contain '-'.
        self.window_id = f"w-{window.provider[1:]}-{window.path[1:].replace('/', '-')}"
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
            code = reply.get("error", {}).get("code", "UNKNOWN")
            raise RuntimeError(f"agent-desktop {arguments[0]} refused the scoped operation ({code})")
        return reply["data"]

    def _proven_refs(self, snapshot):
        # v1.4.0 refmap.json records the full AT-SPI ancestry for each retained
        # element. An unknown schema, a menu ref, or a heuristic ref grants no action.
        # Never match controls by title, relative tree position, or accessible name.
        sid = snapshot["snapshot_id"]
        if not isinstance(sid, str) or not re.fullmatch(r"s[a-z0-9]{1,32}", sid):
            raise RuntimeError("Unsupported agent-desktop snapshot ID")
        path = Path(self.state.name, "snapshots", sid, "refmap.json")
        entries = json.loads(path.read_bytes())["inner"]
        proven = {}
        for suffix, entry in entries.items():
            if not re.fullmatch(r"@e[0-9]+", suffix) or entry.get("source_window_id") != self.window_id:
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
                    or owner != self.window.provider or pid != str(self.pid)
                    or prefix + chain[0] != self.window.path):
                continue
            ref = AccessibleRef(owner, prefix + chain[-1])
            proven[ref] = (f"@{sid}:{suffix[1:]}", entry.get("available_actions", []))
        return proven

    def observe(self):
        self.refs.clear()
        self.observed.clear()
        self._root()
        if self.state:
            self.state.cleanup()
        self.state = tempfile.TemporaryDirectory(prefix="codex-window-refs-")
        snapshot = self._call("snapshot", "--window-id", self.window_id, "--max-depth", "32")
        proven = self._proven_refs(snapshot)
        # Host-side traversal preserves the role, password and whole-field checks
        # of our native tools. An offered action always addresses a semantic object.
        tree = super().observe()
        for row in tree:
            for key, action in (("button", "Click"), ("editable", "SetValue")):
                handle = row.get(key)
                if handle is None:
                    continue
                vendor_ref, actions = proven.get(self.observed[handle].ref, (None, ()))
                if vendor_ref is not None and action in actions:
                    self.refs[handle] = vendor_ref
                    row["action_backend"] = "vercel"
                elif self.qt and vendor_ref is None:
                    # Qt often publishes an AccessibleId instead of a retained
                    # Linux ref. This handle came directly from the native
                    # observation above. Check that same object's membership
                    # again on dispatch; never translate a Qt row by name/index.
                    self.refs[handle] = None
                    row["action_backend"] = "atspi"
                else:
                    del row[key], self.observed[handle]
        self._check_open()
        return tree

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

    def close(self):
        super().close()
        self.refs.clear()
        if self.state:
            self.state.cleanup()
            self.state = None
