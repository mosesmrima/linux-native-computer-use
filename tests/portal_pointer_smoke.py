"""Drive the installed Sky runtime against a disposable desktop's public portal."""

import json
import os
import subprocess
import sys
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from kde_portal_remote_smoke import approve as approve_kde
from gnome_portal_restore_smoke import enable_keyboard, wait_for_dialog
from portal_capture_scope_smoke import activate_named, private_lab, scan


def verify_image(image):
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(image))
    pixels = pixbuf.get_pixels()
    for x, y, expected in [(260, 270, (0, 255, 0)), (740, 540, (255, 0, 255))]:
        offset = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
        rgb = tuple(pixels[offset:offset + 3])
        # Remote-desktop overlays and JPEG color conversion can change intensity.
        if len(rgb) != 3 or any((v < 150 if target else v > 65) for v, target in zip(rgb, expected)):
            raise RuntimeError(f"Reference mark at {(x, y)} was {rgb}")


def verify_log(log):
    events = [json.loads(line) for line in log.read_text().splitlines()]
    clicks = [e for e in events if e["kind"] in {"press", "release"}]
    expected = [("press", 120, 180, False, 1), ("release", 120, 180, False, 1),
                ("press", 260, 270, True, 1), ("release", 740, 540, True, 1),
                ("press", 260, 270, False, 1), ("release", 260, 270, False, 1),
                ("press", 260, 270, False, 2), ("release", 260, 270, False, 2)]
    actual = [(e["kind"], round(e["x"]), round(e["y"]), e["shift"], e["count"]) for e in clicks]
    if actual != expected:
        raise RuntimeError(f"Unexpected GTK button events: {actual}, raw events {events}")
    marker = os.environ.get("DESKTOP_CONTROL_TEST_MARKER")
    barrier = os.environ.get("DESKTOP_CONTROL_TEST_PARALLEL_LAB")
    letters = "jkl" if marker == "F9" else "asd"
    chord = [e for e in events if e["kind"] in {"key-down", "key-up"} and e["x"] in set(map(ord, "asdjkl"))]
    wanted = [("key-down", ord(c)) for c in letters] + [("key-up", ord(c)) for c in reversed(letters)]
    if [(e["kind"], e["x"]) for e in chord] != wanted:
        raise RuntimeError(f"The fixture did not receive the three-key chord: {chord}")
    overlap = chord[3]["time_ms"] - chord[2]["time_ms"]
    requested = 350 if barrier else 90
    if overlap < requested - 30:
        raise RuntimeError(f"Observed only {overlap:.1f} ms of the requested {requested} ms hold")
    if not any(e["kind"] == "key-down" and e["x"] == ord("+") for e in events):
        raise RuntimeError("The compositor keymap did not produce a plus sign")
    if barrier:
        (Path(barrier) / f"{marker}.chord-interval").write_text(
            f"{round(chord[2]['time_ms'])} {round(chord[3]['time_ms'])}\n")
    print(f"MEASURED: GTK observed all three keys held for {overlap:.1f} ms of a requested {requested} ms chord", flush=True)
    axes = [(int(e["x"] > 0) - int(e["x"] < 0), int(e["y"] > 0) - int(e["y"] < 0))
            for e in events if e["kind"] == "scroll" and (e["x"] or e["y"])]
    if axes != [(0, 1), (-1, 0), (0, -1), (1, 0)]:
        raise RuntimeError(f"Unexpected application scroll axes: {axes}, events {events}")
    if not any(e["kind"] == "motion" and e["held"] and e["shift"] and
               abs(e["x"] - 470) < 1 and abs(e["y"] - 350) < 1 for e in events):
        raise RuntimeError(f"Missing held midpoint: {events}")


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    log, image = directory / "pointer-events.jsonl", directory / "pointer-frame.jpg"
    with subprocess.Popen([sys.executable, "tests/gtk_pointer_fixture.py", str(log)]) as fixture:
        try:
            with subprocess.Popen(["node", "tests/sky_pointer_smoke.mjs", str(image), str(log)],
                                  env={**os.environ, "DESKTOP_CONTROL_SKY_CONSENT": "session", "DESKTOP_CONTROL_SKY_INPUT": "eis"}) as client:
                try:
                    if backend.endswith(".kde"):
                        approve_kde(backend)
                    else:
                        dialog = wait_for_dialog()
                        enable_keyboard(dialog)
                        nodes = scan(dialog)
                        activate_named(nodes, "Share")
                    if client.wait(timeout=40):
                        raise RuntimeError("Bundled Sky pointer client failed")
                finally:
                    if client.poll() is None:
                        client.kill()
            verify_image(image)
            verify_log(log)
            print("PASS: bundled Sky dragged between both captured marks with Shift held, crossed the midpoint "
                  "with button down, released at destination, double-clicked without Shift, and scrolled in all four directions", flush=True)
        finally:
            fixture.terminate()


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
