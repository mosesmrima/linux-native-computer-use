"""Controller and renderer assertions shared by the GNOME and KDE takeover trials."""
import json
import os
from pathlib import Path
import sys
import time

from desktop_control.compositor_trial import WindowGrant

def wait_for(check, description):
    deadline = time.monotonic() + 10
    while not check():
        if time.monotonic() >= deadline:
            raise RuntimeError(description)
        time.sleep(.06)


def assert_no_human_offers(trace):
    if "application/x-window-trial-" in trace.read_text():
        raise RuntimeError("Electron received a human selection offer during the background edit")


def wait_for_human_offers(trace):
    def offered():
        log = trace.read_text()
        return all(f"application/x-window-trial-{kind}" in log for kind in ("clipboard", "primary"))

    wait_for(offered, "The normal clipboard and primary-selection offers did not return after takeover")


def wait_file(path):
    deadline = time.monotonic() + 12
    while not path.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(f"Timed out waiting for {path.name}")
        time.sleep(0.05)


def expected_agent_text():
    if os.environ.get("COMPOSITOR_PRINTABLE_TEST") == "1":
        return "Venue 7:30 PM! (Fri). " + "".join(chr(ch) for ch in range(32, 127))
    return "agent"


def controller(directory):
    grant = WindowGrant()
    try:
        grant.request()
        wait_file(directory / "go")
        frame, = grant.call("Capture")
        click = (frame["frame"], frame["width"] // 2, frame["height"] * 2 // 3)
        if grant.call("Click", "(sii)", click) != (True,):
            raise RuntimeError("The agent could not click the approved document")
        # The model can spend several seconds before its next tool call.
        time.sleep(3)
        if os.environ.get("COMPOSITOR_PRINTABLE_TEST") == "1":
            for unsupported in ("prefix\n", "prefix\x7f", "prefix☃", "z" * 257):
                if grant.call("Type", "(s)", (unsupported,)) != (False,):
                    raise RuntimeError("The compositor accepted unsupported text")
        if grant.call("Type", "(s)", (expected_agent_text(),)) != (True,):
            raise RuntimeError("The approved Electron document refused agent input")
        previous, = grant.call("Capture")
        (directory / "agent-done").touch()
        wait_file(directory / "taken")
        if (grant.call("State") != ("closed",) or grant.call("Capture") != ({},) or
                grant.call("Click", "(sii)", (previous["frame"], 40, 40)) != (False,) or
                grant.call("Type", "(s)", ("stray",)) != (False,)):
            raise RuntimeError("A controller operation remained live after human takeover")
        (directory / "revoked").touch()
    finally:
        try:
            grant.stop()
        finally:
            grant.bus.close_sync(None)


def event_state(path):
    events = [json.loads(event) for event in path.read_text().splitlines()]
    if any(event["draft"] != "unsaved draft" for event in events):
        raise RuntimeError("Input reached the previously focused draft")
    return events[-1]["confirmation"]


if __name__ == "__main__":
    controller(Path(sys.argv[1]))
