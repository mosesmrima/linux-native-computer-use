#!/usr/bin/env python3
"""Calculate 7 + 5 through semantic button actions in GNOME Calculator."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from gi.repository import GLib

from desktop_control.semantics import Atspi, activate_button_element, application_for_pid, elements

EXPRESSION = ("7", "+", "5", "=")


def displayed_texts(app):
    for node, _ in elements(app):
        if node.get_role() == Atspi.Role.TEXT and node.get_text_iface() is not None:
            yield Atspi.Text.get_text(node, 0, -1).strip()


def exercise(pid, handshake=None):
    app = application_for_pid(pid, timeout=8)
    deadline = time.monotonic() + 4
    buttons = {}
    while time.monotonic() < deadline:
        nodes = [node for node, _ in elements(app)]
        buttons = {node.get_name(): node for node in nodes if node.get_role() == Atspi.Role.PUSH_BUTTON}
        if all(name in buttons for name in EXPRESSION):
            break
        time.sleep(0.05)
    else:
        raise LookupError("Calculator did not expose all buttons for 7 + 5 =")
    if handshake:
        windows = [node for node in nodes if node.get_role() == Atspi.Role.FRAME]
        if any(window.get_state_set().contains(Atspi.StateType.ACTIVE) for window in windows):
            raise RuntimeError("Calculator has foreground focus before the test")
        (handshake / "calculator-ready").touch()
        deadline = time.monotonic() + 8
        while not (handshake / "input-events.log").stat().st_size:
            if time.monotonic() >= deadline:
                raise RuntimeError("Coexistence test did not start the input sequence")
            time.sleep(0.005)

    acknowledgements = []
    for name in EXPRESSION:
        activate_button_element(buttons[name])
        acknowledgements.append(GLib.get_monotonic_time())
        if handshake:
            if any(window.get_state_set().contains(Atspi.StateType.ACTIVE) for window in windows):
                raise RuntimeError("Semantic activation gave focus to the background Calculator")
            time.sleep(0.065)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if "12" in displayed_texts(app):
            if handshake:
                print(json.dumps({"actions": acknowledgements, "displayed": 12}))
            else:
                print("PASS: GNOME Calculator displayed 12 after four native AT-SPI actions")
            return
        time.sleep(0.075)
    raise RuntimeError(f"Calculator did not display 12: {list(displayed_texts(app))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--handshake", type=Path)
    args = parser.parse_args()
    if args.pid is not None:
        exercise(args.pid, args.handshake)
        return
    if args.handshake:
        parser.error("--handshake requires the isolated Calculator PID")
    with subprocess.Popen(
        ["gnome-calculator", "--mode", "basic"],
        env={**os.environ, "GDK_BACKEND": "wayland", "GTK_A11Y": "atspi", "GSETTINGS_BACKEND": "memory"},
    ) as calculator:
        try:
            exercise(calculator.pid)
        finally:
            if calculator.poll() is None:
                calculator.terminate()


if __name__ == "__main__":
    main()
