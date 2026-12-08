"""Native AT-SPI actions on one observed element: what it supports and how to perform it.

Every action here is semantic (AT-SPI Action, Selection, Value or EditableText calls on the exact
element). Nothing moves the pointer, synthesises keys, or focuses a window on our behalf.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

# Internal action names. "button" and "editable" are the original press/set-text handles.
LEGACY_ACTIONS = frozenset({"button", "editable"})
VERBS = ("click", "toggle", "check", "uncheck", "select_option", "expand", "collapse", "scroll",
         "set_value", "clear")
# How each internal action is spelled as a linux-window command.
COMMAND_NAMES = {"button": "press", "editable": "set-text", **{verb: verb.replace("_", "-") for verb in VERBS}}
DIRECTIONS = ("up", "down", "left", "right")
MAX_OPTION_CHARACTERS = 256
MAX_SCROLL_AMOUNT = 50
MAX_VISIBLE_TEXT = 4096

_role = Atspi.Role
TOGGLE_ROLES = frozenset(role for role in (
    _role.CHECK_BOX, _role.TOGGLE_BUTTON, _role.CHECK_MENU_ITEM, _role.RADIO_BUTTON, _role.RADIO_MENU_ITEM,
    getattr(_role, "SWITCH", None)) if role is not None)
RADIO_ROLES = frozenset({_role.RADIO_BUTTON, _role.RADIO_MENU_ITEM})
SELECT_ROLES = frozenset({_role.COMBO_BOX, _role.LIST, _role.LIST_BOX, _role.PAGE_TAB_LIST, _role.TREE,
                          _role.TREE_TABLE, _role.TABLE, _role.MENU})
VALUE_ROLES = frozenset({_role.SLIDER, _role.SPIN_BUTTON, _role.SCROLL_BAR, _role.DIAL})
CLICK_NAMES = ("click", "activate", "press")
TOGGLE_NAMES = ("toggle", "click", "activate", "press")
EXPAND_NAMES = ("expand or contract", "expand or collapse", "expand", "collapse", "toggle", "activate", "click")


def action_names(node: Any) -> tuple[str, ...]:
    action = node.get_action_iface()
    if action is None:
        return ()
    count = min(action.get_n_actions(), 32)
    return tuple(action_name(action, index) for index in range(count))


def action_name(action: Any, index: int) -> str:
    """One action's name, or "" when the toolkit lists it but cannot name it.

    GTK 4.14 can report a count and then answer "No action with index 0"; that action is unusable,
    but it must not make the whole observe fail, and the positions of the others must not shift.
    """
    from gi.repository import GLib

    try:
        return (action.get_action_name(index) or "").casefold()
    except GLib.Error:
        return ""


def _has(node: Any, state: Any) -> bool:
    return node.get_state_set().contains(state)


def _scroll_bars(node: Any) -> list[Any]:
    if node.get_role() == _role.SCROLL_BAR:
        return [node] if node.get_value_iface() is not None else []
    bars = []
    for index in range(min(node.get_child_count(), 16)):
        child = node.get_child_at_index(index)
        if child is not None and child.get_role() == _role.SCROLL_BAR and child.get_value_iface() is not None:
            bars.append(child)
    return bars


def _selectable_item(node: Any) -> bool:
    if not _has(node, Atspi.StateType.SELECTABLE):
        return False
    parent = node.get_parent()
    return parent is not None and parent.get_selection_iface() is not None


def native_actions(node: Any) -> frozenset[str]:
    """Verbs the element supports through AT-SPI alone (legacy press/set-text excluded)."""
    if not _has(node, Atspi.StateType.SENSITIVE):
        return frozenset()
    role, names = node.get_role(), set(action_names(node))
    found = set()
    if names & set(CLICK_NAMES):
        found.add("click")
    if (role in TOGGLE_ROLES or _has(node, Atspi.StateType.CHECKABLE)) and names & set(TOGGLE_NAMES):
        found.update({"check"} if role in RADIO_ROLES else {"toggle", "check", "uncheck"})
    if _has(node, Atspi.StateType.EXPANDABLE) and names & set(EXPAND_NAMES):
        found.update({"expand", "collapse"})
    if (role in SELECT_ROLES and node.get_selection_iface() is not None) or _selectable_item(node):
        found.add("select_option")
    if role in VALUE_ROLES and node.get_value_iface() is not None and role != _role.SCROLL_BAR:
        found.add("set_value")
    if _scroll_bars(node):
        found.add("scroll")
    return frozenset(found)


def visible_text(node):
    """A label's or field's text, bounded; None when it has no text interface."""
    text = node.get_text_iface()
    if text is None:
        return None
    length = min(text.get_character_count(), MAX_VISIBLE_TEXT)
    return Atspi.Text.get_text(text, 0, length) if length > 0 else ""


def public_actions(actions: frozenset[str]) -> list[str]:
    """The command names an agent types, in a stable order."""
    order = ("button", "editable", *VERBS)
    return [COMMAND_NAMES[name] for name in order if name in actions]


# -- performing ----------------------------------------------------------------------------------

def _do_named(node: Any, preferred: tuple[str, ...], check: Callable[[], None]) -> None:
    names = action_names(node)
    for wanted in preferred:
        if wanted in names:
            check()
            if not node.get_action_iface().do_action(names.index(wanted)):
                raise RuntimeError("The application rejected the action")
            return
    raise LookupError("The element does not expose that action")


def _set_state(node: Any, state: Any, wanted: bool, names: tuple[str, ...], check: Callable[[], None]) -> dict:
    if _has(node, state) == wanted:
        return {"accepted": True, "changed": False}
    _do_named(node, names, check)
    return {"accepted": True, "changed": True}


def _option_children(node: Any) -> list[Any]:
    children = [node.get_child_at_index(i) for i in range(min(node.get_child_count(), 512))]
    children = [child for child in children if child is not None]
    # A GTK 3 combo box keeps its options in one menu child; its Selection still indexes them.
    if node.get_role() == _role.COMBO_BOX and len(children) == 1 and children[0].get_role() in (_role.MENU, _role.LIST):
        inner = children[0]
        return [inner.get_child_at_index(i) for i in range(min(inner.get_child_count(), 512))]
    return children


def select_option(node: Any, value: str | None, check: Callable[[], None]) -> dict:
    if value is None:
        if not _selectable_item(node):
            raise LookupError("Pass the option text, or use the handle of a selectable item")
        owner, index = node.get_parent(), node.get_index_in_parent()
    else:
        if not isinstance(value, str) or not 0 < len(value) <= MAX_OPTION_CHARACTERS or "\0" in value:
            raise ValueError(f"Option text must be 1-{MAX_OPTION_CHARACTERS} characters without NUL")
        owner = node
        if owner.get_selection_iface() is None:
            raise LookupError("The element does not support selecting an option")
        matches = [i for i, child in enumerate(_option_children(node))
                   if child is not None and (child.get_name() or "").strip() == value.strip()]
        if len(matches) != 1:
            raise LookupError(f"Expected exactly one option named {value!r}, found {len(matches)}")
        index = matches[0]
    check()
    if not owner.get_selection_iface().select_child(index):
        raise RuntimeError("The application rejected the selection")
    return {"accepted": True}


def check_value_range(node: Any, value: float) -> Any:
    """The element's Value interface, once ``value`` is a finite number within its range."""
    iface = node.get_value_iface()
    if iface is None:
        raise LookupError("The element has no settable value")
    low, high = iface.get_minimum_value(), iface.get_maximum_value()
    if not low <= value <= high:  # also refuses NaN
        raise ValueError(f"Value must be between {low:g} and {high:g}")
    return iface


def set_value(node: Any, value: float, check: Callable[[], None]) -> dict:
    iface = check_value_range(node, value)
    check()
    if not iface.set_current_value(value):
        raise RuntimeError("The application rejected the value")
    return {"accepted": True, "value": iface.get_current_value()}


def scroll(node: Any, direction: str, amount: int, check: Callable[[], None]) -> dict:
    if direction not in DIRECTIONS:
        raise ValueError(f"Direction must be one of {', '.join(DIRECTIONS)}")
    if not 1 <= amount <= MAX_SCROLL_AMOUNT:
        raise ValueError(f"Amount must be between 1 and {MAX_SCROLL_AMOUNT}")
    orientation = Atspi.StateType.VERTICAL if direction in ("up", "down") else Atspi.StateType.HORIZONTAL
    bars = [bar for bar in _scroll_bars(node) if _has(bar, orientation)]
    if not bars:
        raise LookupError(f"The element has no {direction} scroll bar")
    iface = bars[0].get_value_iface()
    low, high, now = iface.get_minimum_value(), iface.get_maximum_value(), iface.get_current_value()
    step = iface.get_minimum_increment() or (high - low) / 20 or 1
    sign = -1 if direction in ("up", "left") else 1
    target = min(high, max(low, now + sign * amount * step))
    check()
    if target != now and not iface.set_current_value(target):
        raise RuntimeError("The application rejected scrolling")
    return {"accepted": True, "moved": target != now}


def clear(node: Any, check: Callable[[], None]) -> dict:
    edit = node.get_editable_text_iface()
    if edit is None:
        raise LookupError("The element is not an editable text field")
    check()
    if not edit.set_text_contents(""):
        raise RuntimeError("The application rejected clearing the field")
    return {"accepted": True}


def perform_native(node: Any, action: str, params: dict[str, Any], check: Callable[[], None]) -> dict:
    """Perform one verb on an element already proven to be in scope."""
    if action == "click":
        _do_named(node, CLICK_NAMES, check)
        return {"accepted": True}
    if action == "toggle":
        _do_named(node, TOGGLE_NAMES, check)
        return {"accepted": True}
    if action in ("check", "uncheck"):
        return _set_state(node, Atspi.StateType.CHECKED, action == "check", TOGGLE_NAMES, check)
    if action in ("expand", "collapse"):
        return _set_state(node, Atspi.StateType.EXPANDED, action == "expand", EXPAND_NAMES, check)
    if action == "select_option":
        return select_option(node, params.get("value"), check)
    if action == "set_value":
        return set_value(node, float(params["value"]), check)
    if action == "scroll":
        amount = params.get("amount")
        return scroll(node, params.get("direction") or "down", 3 if amount is None else amount, check)
    if action == "clear":
        return clear(node, check)
    raise LookupError(f"Unknown element action: {action}")
