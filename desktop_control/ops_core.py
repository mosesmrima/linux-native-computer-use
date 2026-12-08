"""Core window operations: read the window, press a button, replace a field's text."""

from __future__ import annotations

import json
from typing import Any

from .window_ops import Argument, Operation, register


def _tool(grant: Any, name: str, args: dict[str, Any]) -> Any:
    items = grant.tools.dispatch(name, args)
    return json.loads(items[0]["text"])


register(Operation(
    "observe", "read the window's controls, text and current handles",
    lambda grant, _args: _tool(grant, "window_observe", {}),
))
register(Operation(
    "press", "activate an observed button without moving the pointer or focus",
    lambda grant, args: _tool(grant, "window_press", {"button": args["button"]}),
    arguments=(Argument("button", "button handle from the latest observe"),),
    mutating=True,
))
register(Operation(
    "set_text", "replace the full value of an observed editable field",
    lambda grant, args: _tool(grant, "window_set_text", {"editable": args["editable"], "text": args["text"]}),
    arguments=(Argument("editable", "editable handle from the latest observe"),
               Argument("text", "new value, or - to read it from standard input", stdin=True)),
    mutating=True,
))
