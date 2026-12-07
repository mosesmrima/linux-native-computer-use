"""Check independent evidence produced by a running Electron renderer."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def edit_chunks():
    if os.environ.get("COMPOSITOR_ELECTRON_UNICODE") == "1":
        return ["café Ελληνικά Nairobi ☃", " X!"]
    return ["venue ", "confirmed ", "for friday"]


def click_point(width, height):
    if os.environ.get("COMPOSITOR_ELECTRON"):
        return width * 2 // 3, height * 3 // 4
    return width // 2, height // 2


def check_overlap(directory, monitor, x, y):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    image = GdkPixbuf.Pixbuf.new_from_file(str(directory / "agent.png"))
    local_x, local_y = click_point(image.get_width(), image.get_height())
    # The fixture fixes the target's origin on the independent monitor. Use a
    # 64px patch around the click to allow for the compositor's decoration inset.
    crop = f"crop=64:64:{x + local_x - 32}:{y + local_y - 32},format=rgb24"
    sample = subprocess.check_output(["ffmpeg", "-nostdin", "-loglevel", "error", "-sseof", "-1",
        "-i", str(directory / monitor), "-vf", crop, "-frames:v", "1", "-f", "rawvideo", "-"])
    orange = bytes.fromhex("fad18c")
    matching = sum(max(abs(sample[i + c] - orange[c]) for c in range(3)) < 20
                   for i in range(0, len(sample), 3))
    if len(sample) != 64 * 64 * 3 or matching < 64 * 64 * .98:
        raise RuntimeError("The unshared sibling did not visibly cover the background click location")
    print("PASS: independent monitor shows the unshared Electron window covering the target click", flush=True)


def check_frame(path):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    image = GdkPixbuf.Pixbuf.new_from_file(str(path))
    pixels = image.get_pixels()
    alpha = b"\xff" if image.get_has_alpha() else b""
    if pixels.count((bytes.fromhex("225d7e") + alpha) * 8) < 12:
        raise RuntimeError("The captured frame does not contain the Electron heading")
    if (bytes.fromhex("fad18c") + alpha) * 8 in pixels:
        raise RuntimeError("The approved capture included the unshared Electron sibling")
    if (bytes.fromhex("fbf2ff") + alpha) * 8 in pixels:
        raise RuntimeError("The partially covering foreground editor leaked into the selected-window capture")


def check_ready(events, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if events.exists() and events.stat().st_size:
            first = json.loads(events.read_text().splitlines()[0])
            if (first["kind"], first["field"], first["draft"], first["confirmation"]) != (
                "ready", "draft", "unsaved draft", ""
            ):
                raise RuntimeError(f"Unexpected initial Electron fields: {first}")
            if os.environ.get("COMPOSITOR_ELECTRON_SIBLING") == "1":
                check_sibling(events)
            return
        time.sleep(.05)
    raise RuntimeError("Electron did not confirm its initial field focus before consent")


def check_sibling(events):
    log = events.with_name(events.name + "-sibling")
    observations = [json.loads(line) for line in log.read_text().splitlines()]
    if len(observations) != 1 or observations[0]["kind"] != "ready" or (
            observations[0]["draft"], observations[0]["confirmation"]) != ("unshared draft", "unshared note"):
        raise RuntimeError("The unshared sibling window received input or its fields changed")


def check_result(directory, expect_refusal):
    if os.environ.get("COMPOSITOR_ELECTRON_SIBLING") == "1":
        check_sibling(directory / "electron-events")
    events = [json.loads(line) for line in (directory / "electron-events").read_text().splitlines()]
    if any(e["draft"] != "unsaved draft" for e in events):
        raise RuntimeError("Electron's initially focused draft was modified")
    clicks = [e for e in events if e["kind"] == "pointerdown"]
    edits = [e for e in events if e["kind"] == "input"]
    if expect_refusal:
        if edits or clicks:
            raise RuntimeError("Electron reported an event despite an input refusal")
        return
    if not clicks or any(e["field"] != "confirmation" or not e["trusted"] for e in clicks + edits):
        raise RuntimeError("Expected a native click and edits in the approved confirmation field")
    if not edits or clicks[0]["time"] > edits[0]["time"] or edits[-1]["confirmation"] != "".join(edit_chunks()):
        raise RuntimeError("The Electron renderer did not report the exact requested edit")
    delta = directory / "click-delta"
    if delta.exists() and (len(clicks) != 2 or abs(clicks[1]["x"] - clicks[0]["x"] - int(delta.read_text())) > 1
                           or clicks[0]["y"] != clicks[1]["y"]):
        raise RuntimeError(f"The second accepted click did not move to the requested position: {clicks!r}")
    start, finish = [int((directory / f"peer-{boundary}").read_text()) for boundary in ("start", "finish")]
    if not (start <= clicks[0]["time"] <= edits[-1]["time"] <= finish):
        raise RuntimeError("The requested click and edit did not occur inside the foreground typing interval")


if __name__ == "__main__":
    directory = Path(sys.argv[2])
    if sys.argv[1] == "covered":
        check_overlap(directory, sys.argv[3], int(sys.argv[4]), int(sys.argv[5]))
    elif sys.argv[1] == "ready":
        check_ready(directory / "electron-events")
    elif sys.argv[1] in ("positive", "refusal"):
        check_result(directory, sys.argv[1] == "refusal")
    else:
        raise ValueError("Expected ready, positive or refusal")
