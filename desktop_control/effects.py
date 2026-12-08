"""Check that a mutating window operation visibly changed the approved window.

Before a mutating operation the session takes a cheap witness of the granted window: one record per
accessible node (role, name, a bounded text/value, and the states an action can change). After the
operation it polls the witness for a short, bounded settle time and reports what changed. An
operation whose arguments name an ``editable`` and a ``text`` also gets a read-back of that field.

The witness never consumes observation handles, so taking one before the action is safe. Window
content in the effect is untrusted data, exactly like ``observe`` output.
"""

from __future__ import annotations

import difflib
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

SETTLE_SECONDS = 1.0
POLL_SECONDS = 0.05
MAX_CHANGES = 8
MAX_VALUE = 120  # characters of a value kept in the witness and shown in a diff
MAX_NODES = 256
MAX_SURFACE_NODES = 96  # per dialog/menu, matching observe's surface bound
_IDENTIFIER = re.compile(r"[a-z][a-z_]{0,39}")  # agent-desktop verdicts: observed, delivered_verified, ...
# States an action can flip. Focus and window activity are left out: the person at the desktop
# changes them all the time, so they would make a no-op look like an effect.
TRACKED_STATES = frozenset({
    "armed", "busy", "checked", "collapsed", "editable", "enabled", "expanded", "indeterminate",
    "pressed", "selected", "sensitive", "showing", "visible", "visited",
})


@dataclass(frozen=True)
class Node:
    role: str
    name: str
    value: str | None
    states: tuple[str, ...]
    depth: int


Witness = tuple[Node, ...]


# -- reading the window ------------------------------------------------------------------------

def _walk(root: Any, accept: Callable[[Any], bool], limit: int = MAX_NODES) -> Iterator[tuple[Any, int]]:
    from .semantics import elements

    return elements(root, limit=limit, accept=accept)


def _node_value(node: Any) -> str | None:
    """A bounded text or numeric value, read live over AT-SPI (not from the name cache)."""
    from gi.repository import Atspi

    text = node.get_text_iface()
    if text is not None:
        count = Atspi.Text.get_character_count(text)
        if count > 0:
            return Atspi.Text.get_text(text, 0, min(count, MAX_VALUE))
    value = node.get_value_iface()
    if value is not None:
        return repr(Atspi.Value.get_current_value(value))
    return None


def _drain_events(limit: int = 256) -> None:
    """Deliver queued AT-SPI change events so cached names and states are current."""
    try:
        from gi.repository import GLib
    except ImportError:  # pragma: no cover - the daemon always has PyGObject
        return
    context = GLib.MainContext.default()
    for _ in range(limit):
        if not context.iteration(False):
            break


def _states(node: Any) -> tuple[str, ...]:
    nicks = (getattr(state, "value_nick", str(state)) for state in node.get_state_set().get_states())
    return tuple(sorted(nick for nick in nicks if nick in TRACKED_STATES))


def _roots(scope: Any) -> list[tuple[Any, str | None]]:
    """The approved window plus its own open dialogs/menus when the scope knows them (as observe does)."""
    if hasattr(scope, "_roots"):
        return list(scope._roots())
    return [(scope._root(), None)]


def _read_root(root: Any, kind: str | None, accept: Callable[[Any], bool]) -> list[Node]:
    nodes = [] if kind is None else [Node(role=f"surface:{kind}", name=(root.get_name() or "")[:MAX_VALUE],
                                          value=None, states=(), depth=0)]
    limit = MAX_NODES if kind is None else MAX_SURFACE_NODES
    nodes += [Node(role=node.get_role_name() or "", name=(node.get_name() or "")[:MAX_VALUE],
                   value=_trim(_node_value(node)), states=_states(node), depth=depth)
              for node, depth in _walk(root, accept, limit)]
    return nodes


def read_witness(scope: Any) -> Witness:
    """Read the granted window and its own surfaces (the scope ``observe`` reads) without touching handles.

    Actions can reach the app's dialogs and menus, so their opening, closing and contents count as effects.
    A surface that closes while it is being read is skipped; the main window failing is an error.
    """
    _drain_events()
    nodes: list[Node] = []
    for root, kind in _roots(scope):
        try:
            nodes += _read_root(root, kind, scope._same_provider)
        except _gi_errors():
            if kind is None:
                raise
    return tuple(nodes)


def field_ref(scope: Any, handle: Any) -> Any:
    """The accessible reference behind an editable handle of the current observation, if any."""
    control = getattr(scope, "observed", {}).get(handle) if isinstance(handle, str) else None
    return getattr(control, "ref", None)


def read_field(scope: Any, ref: Any) -> str | None:
    """The complete current text of the field ``ref`` in the granted window, or None if unreadable."""
    from .semantics import AccessibleRef, complete_field_text

    for node, _depth in _walk(scope._root(), scope._same_provider):
        if AccessibleRef.from_node(node) == ref:
            return complete_field_text(node)
    return None


# -- comparing witnesses -----------------------------------------------------------------------

def _trim(value: str | None) -> str | None:
    if value is None or len(value) <= MAX_VALUE:
        return value
    return value[:MAX_VALUE] + "..."


def _label(node: Node) -> str:
    return f"{node.role} {node.name!r}" if node.name else node.role


def _describe(old: Node, new: Node) -> str:
    parts = []
    if old.role != new.role:
        parts.append(f"role {old.role} -> {new.role}")
    if old.name != new.name:
        parts.append(f"name {_trim(old.name)!r} -> {_trim(new.name)!r}")
    if old.value != new.value:
        parts.append(f"value {_trim(old.value)!r} -> {_trim(new.value)!r}")
    gained = sorted(set(new.states) - set(old.states))
    lost = sorted(set(old.states) - set(new.states))
    if gained:
        parts.append("+" + ",".join(gained))
    if lost:
        parts.append("-" + ",".join(lost))
    if not parts:
        parts.append(f"depth {old.depth} -> {new.depth}")
    return f"{_label(old)}: {'; '.join(parts)}"


def diff(before: Witness, after: Witness) -> dict[str, Any]:
    """Short, human-readable differences between two witnesses."""
    changed: list[str] = []
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        pairs = list(zip(before[i1:i2], after[j1:j2], strict=False))
        changed.extend(_describe(old, new) for old, new in pairs)
        removed += (i2 - i1) - len(pairs)
        added += (j2 - j1) - len(pairs)
    if len(changed) > MAX_CHANGES:
        changed = [*changed[:MAX_CHANGES], f"... {len(changed) - MAX_CHANGES} more"]
    return {"changed": changed, "added": added, "removed": removed}


# -- verifying an operation --------------------------------------------------------------------

@dataclass(frozen=True)
class Probe:
    scope: Any
    before: Witness | None
    expected_text: str | None = None
    ref: Any = None
    error: str | None = None


# AttributeError: a backend scope without the tree readers (e.g. a visual-only scope) is unverifiable, not broken.
_READ_ERRORS = (LookupError, RuntimeError, ValueError, TypeError, OSError, AttributeError)


class Verifier:
    """Take a witness before a mutating operation and report its effect afterwards."""

    def __init__(self, *, read: Callable[[Any], Witness] = read_witness,
                 read_field: Callable[[Any, Any], str | None] = read_field,
                 field_ref: Callable[[Any, Any], Any] = field_ref,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 settle_seconds: float = SETTLE_SECONDS, interval: float = POLL_SECONDS):
        self.read, self.read_field, self.field_ref = read, read_field, field_ref
        self.clock, self.sleep = clock, sleep
        self.settle_seconds, self.interval = settle_seconds, interval

    def before(self, scope: Any, operation: str, args: dict[str, Any]) -> Probe:
        expected = args.get("text") if "editable" in args and isinstance(args.get("text"), str) else None
        ref = self.field_ref(scope, args.get("editable")) if expected is not None else None
        try:
            witness = self.read(scope)
        except PermissionError:
            raise
        except _READ_ERRORS + _gi_errors() as error:
            return Probe(scope, None, error=f"could not read the window before {operation}: {error}")
        return Probe(scope, witness, expected, ref)

    def after(self, probe: Probe, result: Any) -> dict[str, Any]:
        adapter = result.get("adapter_effect") if isinstance(result, dict) else None
        if probe.before is None:
            return _with_adapter({"verified": False, "error": probe.error}, adapter)
        try:
            effect = self._settle(probe)
        except PermissionError:
            raise
        except _READ_ERRORS + _gi_errors() as error:
            effect = {"verified": False, "error": f"could not read the window after the action: {error}"}
        # For set-text only the read-back decides, even when that read failed.
        if adapter and adapter.get("effect") == "observed" and probe.expected_text is None:
            effect["verified"] = True
        return _with_adapter(effect, adapter)

    def attach(self, probe: Probe, result: Any) -> Any:
        """The operation's result with its original keys and an added ``effect``."""
        effect = self.after(probe, result)
        if not isinstance(result, dict):
            return {"result": result, "effect": effect}
        kept = {key: value for key, value in result.items() if key != "adapter_effect"}
        return {**kept, "effect": effect}

    def _settle(self, probe: Probe) -> dict[str, Any]:
        started = self.clock()  # the action has returned; give async UIs a bounded time to settle
        deadline = started + self.settle_seconds
        while True:
            witness = self.read(probe.scope)
            changes = diff(probe.before, witness)
            text_matches = self._text_matches(probe)
            changed = bool(changes["changed"] or changes["added"] or changes["removed"])
            done = text_matches if text_matches is not None else changed
            if done or self.clock() >= deadline:
                break
            self.sleep(self.interval)
        effect: dict[str, Any] = {"verified": bool(done), **changes,
                                  "waited_ms": max(0, round((self.clock() - started) * 1000))}
        if text_matches is not None:
            effect["text_matches"] = text_matches
        return effect

    def _text_matches(self, probe: Probe) -> bool | None:
        if probe.expected_text is None:
            return None
        if probe.ref is None:
            return False
        return self.read_field(probe.scope, probe.ref) == probe.expected_text


def _with_adapter(effect: dict[str, Any], adapter: dict[str, Any] | None) -> dict[str, Any]:
    return {**effect, "adapter": adapter} if adapter else effect


def _gi_errors() -> tuple[type[BaseException], ...]:
    try:
        from gi.repository import GLib
    except ImportError:  # pragma: no cover
        return ()
    return (GLib.Error,)


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def summarize_adapter(data: Any) -> dict[str, Any] | None:
    """Keep agent-desktop's effect verdicts (short identifiers such as "observed") from an action reply.

    Its ``details.witness_diff`` and ``post_state`` are dropped on purpose: agent-desktop reads the
    window without our protected-field filter, so they could carry password text. Our own diff is
    built from the same filtered subtree ``observe`` reads.
    """
    if not isinstance(data, dict):
        return None
    summary = {key: data[key] for key in ("effect", "disposition") if _identifier(data.get(key))}
    return summary or None

