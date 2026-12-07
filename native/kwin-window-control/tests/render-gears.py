"""Check the orientation and boundaries of the Mesa 9 es2gears surface."""
import os
import sys
import time
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
from desktop_control.compositor_trial import WindowGrant


def capture(directory):
    grant = WindowGrant()
    try:
        grant.request()
        deadline = time.monotonic() + 10
        while not (directory / "covered").exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("The test operator did not cover the target")
            time.sleep(.05)
        frame, = grant.call("Capture")
        if not frame or (frame["width"], frame["height"]) != (300, 300):
            raise RuntimeError("Expected one 300×300 gear root surface")
        if os.environ.get("KWIN_TRIAL_LIBRARY_DIR"):
            trace = (directory / "gears.trace").read_text()
            if '.capabilities(2)' not in trace or '.get_pointer(' in trace:
                raise RuntimeError("Expected the virtual KWin seat to expose a keyboard only")
            if (grant.call("Click", "(sii)", (frame["frame"], 150, 150)) != (False,) or
                    grant.call("Type", "(s)", ("read only",)) != (False,)):
                raise RuntimeError("A capture-only grant accepted an input operation")
        image = directory / "gears.png"
        image.write_bytes(bytes(frame["png"]))
        (directory / "captured").touch()
        deadline = time.monotonic() + 12
        while grant.call("State") == ("approved",) and time.monotonic() < deadline:
            time.sleep(.05)
        if grant.call("State") != ("closed",) or grant.call("Capture") != ({},):
            raise RuntimeError("KWin still permitted capture after its Stop button was pressed")
    finally:
        grant.stop()
        grant.bus.close_sync(None)
    pixels = GdkPixbuf.Pixbuf.new_from_file(str(image))
    data = pixels.get_pixels()
    groups = [[], [], []]
    for y in range(pixels.get_height()):
        for x in range(pixels.get_width()):
            start = y * pixels.get_rowstride() + x * pixels.get_n_channels()
            rgb = data[start:start + 3]
            if x in (0, 299) and y in (0, 299) and any(rgb):
                raise RuntimeError("The opaque black gear background is missing")
            principal = max(rgb)
            if principal > 95 and min(rgb) < 35 and sum(rgb) - principal < principal * .65:
                groups[rgb.index(principal)].append((x, y))
    if any(len(group) < 100 for group in groups):
        raise RuntimeError("Missing red, green or blue gear in the GPU capture")
    red, green, blue = [[sum(pt[i] for pt in group) / len(group) for i in (0, 1)] for group in groups]
    if green[0] - red[0] < 65 or min(green[1], red[1]) - blue[1] < 60:
        raise RuntimeError("Gear positions do not match the upright Mesa scene")
    print("PASS: selected, fully covered DMA-BUF surface rendered upright and KWin Stop revoked capture", flush=True)


if __name__ == "__main__":
    if os.environ.get("WAYLAND_DISPLAY") != "wayland-kde-lab":
        raise SystemExit("Use the isolated KWin test session")
    capture(Path(sys.argv[1]))
