"""Act as the user in the scoped command's GTK picker on a disposable desktop."""

import time

from gi.repository import GLib

from desktop_control.semantics import Atspi, activate_button_element, application_for_pid, elements


def select_in_chooser(pid, identifying_text):
    chooser = application_for_pid(pid, timeout=6)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            chooser.clear_cache_single()
            buttons = [node for node, _ in elements(chooser) if node.get_role() == Atspi.Role.PUSH_BUTTON
                       and identifying_text in (node.get_name() or "")]
        except GLib.Error:
            # Qt may replace an accessible object while its picker opens.
            time.sleep(.1)
            continue
        if len(buttons) == 1:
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
