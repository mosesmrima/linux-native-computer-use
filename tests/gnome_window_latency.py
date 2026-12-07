"""Measure the native caller-to-renderer path inside a private GNOME session.

Set MUTTER_LATENCY_TEST=1 for tests/compositor-seat/run-gnome.sh and supply the
MUTTER_BUILD and COMPOSITOR_ELECTRON paths. MUTTER_LATENCY_SAMPLES selects
5–32 measured iterations (default 24). MUTTER_LATENCY_REFERENCE=1 adds a PNG
capture using the previous decoder before each capture-click-type sequence.
"""
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

from gi.repository import Gio

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from desktop_control.compositor_trial import WindowGrant
from electron_checks import check_ready
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from gnome_qt_surface_video import prepare_foreground_keyboard
from gnome_turn import approve, operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from takeover_checks import wait_file


def observed(events, kind, expected):
    """Return a monotonic upper bound on receipt, including IPC and polling."""
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        position = events.tell()
        line = events.readline()
        if not line.endswith("\n"):
            events.seek(position)
            time.sleep(.0005)
            continue
        receipt = time.monotonic_ns()
        event = json.loads(line)
        if (event["kind"] != kind or not event["trusted"] or event["field"] != "confirmation" or
                event["draft"] != "unsaved draft" or event["confirmation"] != expected):
            raise RuntimeError(f"Unexpected Electron receipt for {kind}: {event}")
        return receipt
    raise TimeoutError(f"Missing Electron {kind} receipt")


def load_snapshot():
    return {
        "host_load_1m": round(os.getloadavg()[0], 2),
        "online_cpus_in_affinity": len(os.sched_getaffinity(0)),
        "cpu_pressure_some": Path("/proc/pressure/cpu").read_text().splitlines()[0],
    }


def milliseconds(start, end):
    return round((end - start) / 1_000_000, 3)


def summary(samples):
    ordered = sorted(samples)
    return {"n": len(ordered), "p50_ms": round(statistics.median(ordered), 2),
            "p95_ms": round(ordered[math.ceil(.95 * len(ordered)) - 1], 2)}


def capture(grant):
    start = time.monotonic_ns()
    frame, = grant.call("Capture")
    if not frame:
        raise RuntimeError("Selected-window capture failed")
    png = bytes(frame["png"])
    elapsed = milliseconds(start, time.monotonic_ns())
    if not png.startswith(b"\x89PNG"):
        raise RuntimeError("Capture did not return a PNG")
    return frame, elapsed


def measure(directory):
    grant = WindowGrant()
    count = int(os.environ.get("MUTTER_LATENCY_SAMPLES", "24"))
    if not 5 <= count <= 32:
        raise ValueError("MUTTER_LATENCY_SAMPLES must be between 5 and 32")
    reference = os.environ.get("MUTTER_LATENCY_REFERENCE") == "1"
    try:
        grant.request()
        wait_file(directory / "go")
        stages = {key: [] for key in ("capture_round_trip", "click_dispatch", "click_observed",
                                       "type_dispatch", "type_observed")}
        if reference:
            stages["reference_capture_round_trip"] = []
        expected = ""
        retries = 0
        warmup = 3
        before = load_snapshot()
        with (directory / "electron-events").open() as events:
            events.seek(0, os.SEEK_END)
            for i in range(warmup + count):
                # Prevent repeated clicks from selecting a word or a line in the editor.
                # This interval is outside all measured operations.
                time.sleep(.65)
                collect = i >= warmup
                # Compare the previous recursive client decoder in the same session.
                # Its frame can go stale while it walks the PNG byte-by-byte.
                if reference:
                    with patch("desktop_control.compositor_trial.unpack_capture", lambda reply: reply.unpack()):
                        _, elapsed = capture(grant)
                    if collect:
                        stages["reference_capture_round_trip"].append(elapsed)
                for attempt in range(12):
                    frame, elapsed = capture(grant)
                    if collect:
                        stages["capture_round_trip"].append(elapsed)
                    click = (frame["frame"], frame["width"] // 2, frame["height"] * 3 // 4)
                    click_start = time.monotonic_ns()
                    accepted, = grant.call("Click", "(sii)", click)
                    click_end = time.monotonic_ns()
                    if accepted:
                        break
                    if collect:
                        retries += 1
                else:
                    raise RuntimeError("Could not obtain a stable frame for the measured click")
                pointer_receipt = observed(events, "pointerdown", expected)
                letter = chr(ord("a") + i % 26)
                type_start = time.monotonic_ns()
                accepted, = grant.call("Type", "(s)", (letter,))
                type_end = time.monotonic_ns()
                if not accepted:
                    raise RuntimeError("Typing refused during measurement")
                expected += letter
                text_receipt = observed(events, "input", expected)
                if collect:
                    stages["click_dispatch"].append(milliseconds(click_start, click_end))
                    stages["click_observed"].append(milliseconds(click_start, pointer_receipt))
                    stages["type_dispatch"].append(milliseconds(type_start, type_end))
                    stages["type_observed"].append(milliseconds(type_start, text_receipt))
        result = {
            "capture_decoder": "workspace", "compare_reference_capture": reference,
            "warmup_iterations": warmup, "completed_iterations": count,
            "click_refusals_excluding_warmup": retries, "image_size": [frame["width"], frame["height"]],
            "load_at_start": before, "load_at_end": load_snapshot(), "samples_ms": stages,
            "summary": {name: summary(values) for name, values in stages.items()},
        }
        (directory / "latency.json").write_text(json.dumps(result, indent=2))
    finally:
        try:
            grant.stop()
        finally:
            grant.bus.close_sync(None)


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    shell, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, shell)
    with ExitStack() as stack:
        target_dir = Path(__file__).resolve().parent / "compositor-seat" / "electron"
        target = launch(stack, [os.environ["COMPOSITOR_ELECTRON"], "--ozone-platform=wayland",
                                "--disable-gpu", f"--user-data-dir={directory / 'profile'}", str(target_dir)],
                        env={**os.environ, "ELECTRON_TEST_EVENTS": str(directory / "electron-events")})
        check_ready(directory / "electron-events")
        place_window(bus, target, 12)
        peer = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        place_window(bus, peer, 535)
        controller = launch(stack, [sys.executable, __file__, "measure", str(directory)])
        approve("Electron window", shell)
        operator_click(bus, 900., 220.)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        press, notes = prepare_foreground_keyboard(bus, session, directory)
        focus = directory / "focus.log"
        baseline = len(focus.read_text().splitlines())
        sent = ""
        deadline = time.monotonic() + 160
        (directory / "go").touch()
        while controller.poll() is None:
            if time.monotonic() > deadline:
                raise TimeoutError("Latency run timed out")
            letter = chr(ord("a") + len(sent) % 26)
            press(ord(letter))
            sent += letter
            time.sleep(.075)
        if controller.returncode:
            raise RuntimeError(f"Latency controller exited with status {controller.returncode}")
        settle = time.monotonic() + 2
        while notes.read_text() != sent and time.monotonic() < settle:
            time.sleep(.02)
        if not sent or notes.read_text() != sent:
            raise RuntimeError("The foreground editor did not receive the expected keystrokes")
        if "0" in focus.read_text().splitlines()[baseline:]:
            raise RuntimeError("The foreground editor lost focus during the latency run")
        output = directory / "latency.json"
        result = json.loads(output.read_text())
        result["foreground_characters"] = len(sent)
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(f"PASS: {result['completed_iterations']} measured Electron interactions, "
              f"{len(sent)} foreground characters, timings in {output}", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "measure":
        measure(Path(sys.argv[2]))
    else:
        run(Path(sys.argv[2]))
