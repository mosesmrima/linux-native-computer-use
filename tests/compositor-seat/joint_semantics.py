"""Exercise the Codex host's visual and semantic operations through a single approval."""
import json

from desktop_control.codex import ToolError
from desktop_control.vercel_accessibility import VercelWindow, agent_desktop_binary


def output(grant, name, **args):
    return json.loads(grant.dispatch(name, args)[0]["text"])


def verify(grant, target_button_label, forbidden_label):
    names = {tool["name"] for tool in grant.tools()}
    assert {"window_capture", "window_tree", "window_click_button"} <= names, names
    if agent_desktop_binary():
        assert isinstance(grant.scope, VercelWindow)
    identity = grant.call("AccessibleTarget")
    assert (grant.scope.window.provider, grant.scope.window.path) == identity
    rows = output(grant, "window_tree")
    buttons = [row["button"] for row in rows if row["name"] == target_button_label and "button" in row]
    assert len(buttons) == 1 and forbidden_label not in [row["name"] for row in rows], rows
    frame = output(grant, "window_capture")["frame"]
    assert output(grant, "window_click_button", button=buttons[0], frame=frame)["dispatched"]
    next_frame = output(grant, "window_capture")["frame"]
    try:
        output(grant, "window_click_button", button=buttons[0], frame=next_frame)
    except ToolError:
        pass
    else:
        raise AssertionError("A consumed accessibility handle could be used twice")
    print("PASS: exact surface AT-SPI identity, selected tree, routed button click and refused handle replay", flush=True)
