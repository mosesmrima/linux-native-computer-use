"""Element actions beyond press/set-text, a headless key, and bounded waits.

Every verb takes a handle from the latest ``observe`` (single use, like press) and acts on that one
element of the approved window or of its own open dialogs/menus. Nothing here moves the pointer,
focuses a window or reaches another application.
"""

from __future__ import annotations

import time
from typing import Any

from .element_actions import DIRECTIONS, MAX_SCROLL_AMOUNT
from .window_ops import Argument, Operation, register
from .window_surfaces import SURFACE_KINDS, matches_kind

MAX_WAIT_SECONDS = 30.0
WAIT_POLL_SECONDS = 0.25
MAX_WAIT_TEXT = 256
HANDLE = Argument("handle", "element handle from the latest observe")


def _scope(grant: Any) -> Any:
    return grant.tools.scope


def _verb(name: str) -> Any:
    def run(grant: Any, args: dict[str, Any]) -> Any:
        params = {key: value for key, value in args.items() if key != "handle"}
        return _scope(grant).perform(args["handle"], name, **params)
    return run


def _register_verb(name: str, help_text: str, *extra: Argument) -> None:
    register(Operation(name, help_text, _verb(name), arguments=(HANDLE, *extra), mutating=True))


_register_verb("click", "activate any observed element that lists click (menu items, links, toggles, rows)")
_register_verb("toggle", "flip an observed checkbox, switch or toggle button")
_register_verb("check", "make an observed checkbox, switch or radio button checked (no change if it already is)")
_register_verb("uncheck", "make an observed checkbox or switch unchecked (no change if it already is)")
_register_verb("select_option", "choose OPTION in an observed combo box, list or tab list; with no OPTION, "
               "select the observed item itself",
               Argument("value", "exact option text", required=False))
_register_verb("expand", "expand an observed expander, tree row or disclosure (no change if open)")
_register_verb("collapse", "collapse an observed expander, tree row or disclosure (no change if closed)")
_register_verb("scroll", "scroll an observed scrollable area by its own scroll bar (no pointer)",
               Argument("direction", "up, down, left or right", flag=True, default="down", choices=DIRECTIONS),
               Argument("amount", f"scroll steps, 1-{MAX_SCROLL_AMOUNT}", type="int", flag=True, default=3))
_register_verb("set_value", "set an observed slider or spin button to a number",
               Argument("value", "new number within the control's range", type="float"))
_register_verb("clear", "empty an observed editable field")

register(Operation(
    "key", "send one key or chord (escape, return, tab, ctrl+a ...) to the approved window; refused unless "
    "that window or its dialog is the active window, since keys cannot reach a background window",
    lambda grant, args: _scope(grant).send_key(args["combo"]),
    arguments=(Argument("combo", "key or chord, e.g. escape, return, shift+tab, ctrl+a"),),
    mutating=True,
))


def _wait_condition(scope: Any, args: dict[str, Any]) -> Any:
    """Return what was found (truthy) or a falsy value, for one poll."""
    if args["text"] is not None:
        return scope.contains_text(args["text"])
    return [found for found in scope.open_surfaces() if matches_kind(found["kind"], args["surface"])]


def check_wait_arguments(args: dict[str, Any]) -> None:
    if (args["text"] is None) == (args["surface"] is None):
        raise ValueError("wait needs exactly one of --text or --surface")
    if args["text"] is not None and not 0 < len(args["text"]) <= MAX_WAIT_TEXT:
        raise ValueError(f"wait: --text must be 1-{MAX_WAIT_TEXT} characters")
    if not 0 < args["timeout"] <= MAX_WAIT_SECONDS:
        raise ValueError(f"wait: --timeout must be between 0 and {MAX_WAIT_SECONDS:g} seconds")


def run_wait(grant: Any, args: dict[str, Any], *, clock=time.monotonic, sleep=time.sleep) -> dict[str, Any]:
    check_wait_arguments(args)
    scope = _scope(grant)
    started = clock()
    while True:
        found = _wait_condition(scope, args)
        if bool(found) != args["gone"]:
            result = {"matched": True, "elapsed": round(clock() - started, 2)}
            if isinstance(found, list) and found:
                result["surfaces"] = found
            return result
        if clock() - started >= args["timeout"]:
            return {"matched": False, "elapsed": round(clock() - started, 2)}
        sleep(WAIT_POLL_SECONDS)


register(Operation(
    "wait", "wait (bounded) until text appears in the window, or one of its dialogs/menus/popovers opens; "
    "--gone waits for it to disappear. Does not use up handles",
    run_wait,
    arguments=(Argument("text", "text to look for in the window and its dialogs", flag=True),
               Argument("surface", "kind of surface to wait for", flag=True, choices=SURFACE_KINDS),
               Argument("gone", "wait until it is no longer there", type="bool", flag=True, default=False),
               Argument("timeout", f"seconds to wait, at most {MAX_WAIT_SECONDS:g}", type="float", flag=True,
                        default=10.0)),
))
