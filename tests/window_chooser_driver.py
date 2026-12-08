"""Act as the user in the scoped command's GTK picker on a disposable desktop."""

import time

from gi.repository import GLib

from desktop_control.semantics import Atspi, activate_button_element, application_for_pid, elements


def _find(chooser, role, identifying_text):
    return [node for node, _ in elements(chooser, limit=4096) if node.get_role() == role
            and identifying_text in (node.get_name() or "")]


def _toggle(check_box):
    action = check_box.get_action_iface()
    names = [action.get_action_name(index) or "" for index in range(action.get_n_actions())] if action else []
    if not names:
        raise LookupError(f"The check box {check_box.get_name()!r} exposes no actions")
    if not action.do_action(0):
        raise RuntimeError(f"The check box rejected {names[0]!r}")


def select_in_chooser(pid, identifying_text, *, remember=False):
    """Click the window button containing identifying_text; first tick "Remember this app" if asked."""
    chooser = application_for_pid(pid, timeout=6)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            chooser.clear_cache_single()
            buttons = _find(chooser, Atspi.Role.PUSH_BUTTON, identifying_text)
            boxes = _find(chooser, Atspi.Role.CHECK_BOX, "Remember this app") if remember else [None]
        except GLib.Error:
            # Qt may replace an accessible object while its picker opens.
            time.sleep(.1)
            continue
        if len(buttons) == 1 and len(boxes) == 1:
            if remember:
                _toggle(boxes[0])
                time.sleep(0.2)
            activate_button_element(buttons[0])
            return
        time.sleep(0.04)
    raise RuntimeError("The operator picker did not expose a unique requested window")


def allow_in_dialog(pid, label="Allow"):
    """Act as the user in `linux-window open`'s confirmation dialog, once its button is enabled."""
    dialog = application_for_pid(pid, timeout=10)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            dialog.clear_cache_single()
            buttons = [node for node, _ in elements(dialog) if node.get_role() == Atspi.Role.PUSH_BUTTON
                       and node.get_name() == label
                       and node.get_state_set().contains(Atspi.StateType.SENSITIVE)]
        except GLib.Error:
            time.sleep(.1)
            continue
        if len(buttons) == 1:
            activate_button_element(buttons[0])
            return
        time.sleep(0.1)
    raise RuntimeError(f"The confirmation dialog did not expose an enabled {label!r} button")
