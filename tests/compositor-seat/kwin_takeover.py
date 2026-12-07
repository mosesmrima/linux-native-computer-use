"""Exercise a physical-seat handoff and observe real Wayland selection offers on KDE."""
import os
from pathlib import Path
import subprocess
import sys

from takeover_checks import assert_no_human_offers, event_state, expected_agent_text, wait_for, wait_for_human_offers, wait_file


def key(*args):
    subprocess.run(["xdotool", *args], check=True)


def exercise(directory):
    if os.environ["WAYLAND_DISPLAY"] != "wayland-kde-lab":
        raise RuntimeError("Use only the private KWin test desktop")
    events = directory / "electron-events"
    trace = directory / "wayland.log"
    key("key", "F9")
    wait_file(directory / "selections-ready")
    key("type", "h")
    notes = directory / "peer-text"
    wait_for(lambda: notes.exists() and notes.read_text() == "h",
             "The original keyboard did not type into My Notes")
    key("keydown", "Shift_L")
    (directory / "go").touch()
    wait_file(directory / "agent-done")
    expected = expected_agent_text()
    wait_for(lambda: event_state(events) == expected, "Electron did not receive the agent edit")
    assert_no_human_offers(trace)
    # Xvfb's fixed US keymap assigns keycode 38 to the A key.
    key("key", "38")
    key("keyup", "Shift_L")
    wait_for(lambda: notes.read_text() == "hA", "The physical keyboard lost the human Shift state")
    # Move first; the user has not activated Electron or clicked yet. This
    # separately checks that entering the claimed client ends authority.
    key("mousemove", "180", "470")
    (directory / "taken").touch()
    wait_file(directory / "revoked")
    key("click", "1")
    key("key", "ctrl+End")
    key("type", "q")
    wait_for(lambda: event_state(events) == expected + "q", "The returning human key did not arrive exactly once")
    # Readback after an actual foreground paste is a positive control for the
    # ordinary clipboard. Observe the primary-selection offer separately.
    key("key", "ctrl+v")
    wait_for(lambda: event_state(events) == expected + "qprivate peer clipboard",
             "The normal foreground clipboard failed to reach Electron after takeover")
    wait_for_human_offers(trace)
    if notes.read_text() != "hA":
        raise RuntimeError("Unexpected focus or keyboard delivery in My Notes")
    print("PASS: physical pointer takeover revoked the grant, restored keyboard and clipboard, "
          "and protected both human selection offers during the agent edit", flush=True)


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
