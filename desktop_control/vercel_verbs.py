"""Translate linux-window element verbs to agent-desktop 1.4.0 commands and back.

Pure functions only (no desktop access) so the mapping and argument checks are easy to test.
Every command built here addresses one proven ref, or one proven window ID for ``press``. Nothing
here adds ``--headed`` or ``--force``: agent-desktop stays in strict headless semantic delivery.
"""

from __future__ import annotations

import re
from typing import Any

from .element_actions import MAX_OPTION_CHARACTERS

# agent-desktop "available_actions" -> our internal verbs
_VENDOR_VERBS = {
    "Click": ("click",),
    "Toggle": ("toggle", "check", "uncheck"),
    "Select": ("select_option",),
    "Expand": ("expand",),
    "Collapse": ("collapse",),
    "SetValue": ("set_value",),
}
_SIMPLE = {"click": "click", "toggle": "toggle", "check": "check", "uncheck": "uncheck",
           "expand": "expand", "collapse": "collapse", "clear": "clear"}
# Codes that mean agent-desktop delivered nothing because it cannot map the control safely.
NATIVE_FALLBACK_CODES = frozenset({"ACTION_NOT_SUPPORTED"})

_KEYS = ("return|enter|escape|tab|space|backspace|delete|insert|home|end|pageup|pagedown|"
         "up|down|left|right|f[1-9]|f1[0-2]|[a-z0-9]")
KEY_COMBO = re.compile(rf"(?:(?:ctrl|alt|shift)\+){{0,3}}(?:{_KEYS})")

_REFUSALS = {
    "POLICY_DENIED": "it would take keyboard focus, raise a window or need the physical pointer, which "
                     "background (headless) access never does. Ask the person to do this step",
    "ACTION_NOT_SUPPORTED": "this control or toolkit does not support it without physical input",
    "STALE_REF": "the control changed; observe again",
    "AMBIGUOUS_TARGET": "the control could not be identified uniquely; observe again",
    "ACTION_FAILED": "the application did not accept it",
    "TIMEOUT": "the application did not respond in time",
}


def vendor_actions(available: Any, *, value_role: bool) -> frozenset[str]:
    """Our verbs for an element whose agent-desktop snapshot lists ``available``."""
    if not isinstance(available, list):
        return frozenset()
    found: set[str] = set()
    for name in available:
        found.update(_VENDOR_VERBS.get(name, ()) if isinstance(name, str) else ())
    if not value_role:
        found.discard("set_value")  # text fields use set-text / clear, never a numeric value
    return frozenset(found)


def format_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() and abs(value) < 1e15 else repr(float(value))


def vendor_command(action: str, ref: str, params: dict[str, Any]) -> tuple[list[str], str | None]:
    """The agent-desktop argument list (and standard input) for one verb on one proven ref."""
    if action in _SIMPLE:
        return [_SIMPLE[action], ref], None
    if action == "set_value":
        return ["set-value", ref, "--stdin"], format_number(float(params["value"]))
    if action == "select_option":
        value = params.get("value")
        if not isinstance(value, str) or not 0 < len(value) <= MAX_OPTION_CHARACTERS or "\0" in value:
            raise ValueError(f"Option text must be 1-{MAX_OPTION_CHARACTERS} characters without NUL")
        return ["select", ref, "--", value], None  # "--": an option named "-x" stays a value
    raise LookupError(f"agent-desktop has no route for {action}")


def check_combo(combo: Any) -> str:
    if not isinstance(combo, str) or not KEY_COMBO.fullmatch(combo.casefold()):
        raise ValueError("Use a key such as escape, return, tab, f2, ctrl+a or shift+tab "
                         "(modifiers: ctrl, alt, shift)")
    return combo.casefold()


def refusal_message(command: str, code: str, detail: Any = None) -> str:
    reason = _REFUSALS.get(code, "it refused the scoped operation")
    text = f"agent-desktop {command} did not complete ({code}): {reason}"
    if isinstance(detail, str) and detail.strip():
        text += f". Detail: {detail.strip()[:300]}"
    return text
