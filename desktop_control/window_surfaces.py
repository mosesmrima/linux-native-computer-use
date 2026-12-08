"""The approved window's own transient surfaces: its dialogs, alerts, menus and popovers.

A surface is in scope only when the same accessibility provider (the same application connection as
the approved window) shows it, and it is transient: a dialog, alert, file chooser or menu role, a
popup window holding a menu or list, or a frame the toolkit marks modal (GTK 4 dialogs). Other ordinary main windows of the
same application are never included. GTK 4 popovers live inside the window tree and are found there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

MAX_SURFACES = 4
SURFACE_KINDS = ("any", "dialog", "alert", "menu", "popover")

_role = Atspi.Role
_KIND_BY_ROLE = {
    _role.DIALOG: "dialog", _role.FILE_CHOOSER: "dialog", _role.ALERT: "alert",
    _role.MENU: "menu", _role.POPUP_MENU: "menu",
}
_MENU_ROLES = frozenset({_role.MENU, _role.POPUP_MENU})
# Content of a GTK 3 combo list or entry-completion popup. A bare WINDOW holding anything else (a
# palette, a tool window) is an ordinary window of the application and stays out of scope.
_POPUP_CONTENT_ROLES = frozenset({_role.LIST, _role.LIST_BOX, _role.TABLE, _role.TREE_TABLE, _role.TREE,
                                  _role.SCROLL_PANE})


@dataclass(frozen=True)
class Surface:
    node: Any
    kind: str


def _states(node: Any) -> Any:
    return node.get_state_set()


def _first_child_role(node: Any) -> Any:
    for index in range(min(node.get_child_count(), 4)):
        child = node.get_child_at_index(index)
        if child is not None:
            return child.get_role()
    return None


def surface_kind(node: Any) -> str | None:
    """Classify a top-level accessible of the approved application, or None when out of scope."""
    states = _states(node)
    if states.contains(Atspi.StateType.DEFUNCT) or not states.contains(Atspi.StateType.SHOWING):
        return None
    role = node.get_role()
    if role in _KIND_BY_ROLE:
        return _KIND_BY_ROLE[role]
    if role == _role.WINDOW:  # GTK 3 popup menus and combo lists are bare windows
        child = _first_child_role(node)
        if child in _MENU_ROLES:
            return "menu"
        return "popover" if child in _POPUP_CONTENT_ROLES else None
    if role == _role.FRAME and states.contains(Atspi.StateType.MODAL):
        return "dialog"
    return None


def app_surfaces(app: Any, granted_path: str) -> list[Surface]:
    """Open transient surfaces of the approved window's application, excluding the window itself."""
    app.clear_cache_single()
    found = []
    for index in range(min(app.get_child_count(), 256)):
        node = app.get_child_at_index(index)
        if node is None or node.path == granted_path:
            continue
        kind = surface_kind(node)
        if kind is not None:
            found.append(Surface(node, kind))
            if len(found) >= MAX_SURFACES:
                break
    return found


def inline_popup_kind(node: Any) -> str | None:
    """An open popup inside a window tree: a showing menu, or an opener whose popover is open."""
    states = _states(node)
    if node.get_role() == _role.POPUP_MENU and states.contains(Atspi.StateType.SHOWING):
        return "menu"
    if states.contains(Atspi.StateType.HAS_POPUP) and (
            states.contains(Atspi.StateType.EXPANDED) or states.contains(Atspi.StateType.PRESSED)):
        return "popover"
    return None


def matches_kind(found: str, wanted: str) -> bool:
    return wanted == "any" or found == wanted or (wanted == "dialog" and found == "alert")
