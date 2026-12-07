"""Verify bundled Sky control against a new, focused GNOME Calculator window."""

import os
import subprocess
import time

from desktop_control.semantics import Atspi, activate_button, application_for_pid, elements


with subprocess.Popen(
    ["gnome-calculator", "--mode", "basic"],
    env={**os.environ, "GDK_BACKEND": "wayland", "GTK_A11Y": "atspi", "GSETTINGS_BACKEND": "memory"},
) as calculator:
    try:
        app = application_for_pid(calculator.pid, timeout=8)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any(node.get_role() == Atspi.Role.FRAME and
                   node.get_state_set().contains(Atspi.StateType.ACTIVE)
                   for node, _ in elements(app)):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("Calculator did not get focus; input was withheld")

        activate_button(app, "C")
        subprocess.run(
            ["node", "tests/sky_runtime_smoke.mjs"], timeout=25, check=True,
            env={**os.environ, "DESKTOP_CONTROL_TEST_FOCUS_PID": str(calculator.pid)},
        )
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            displayed = [
                Atspi.Text.get_text(node, 0, -1).strip()
                for node, _ in elements(app)
                if node.get_role() == Atspi.Role.TEXT and node.get_text_iface() is not None
            ]
            if "12" in displayed:
                print("PASS: native GNOME Calculator displayed 12 after bundled Sky input")
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"Calculator did not display 12: {displayed}")
    finally:
        if calculator.poll() is None:
            calculator.terminate()
