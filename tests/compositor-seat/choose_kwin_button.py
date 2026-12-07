"""Test operator: locate the named consent button on the private 1100x700 monitor."""
import csv
import io
import os
import subprocess
import sys
import time


def click_button(title):
    if os.environ.get("WAYLAND_DISPLAY") != "wayland-kde-lab":
        raise RuntimeError("Picker automation requires the private KWin test display")
    subprocess.run(["xdotool", "mousemove", "100", "620"], check=True)
    left, top = 464, 380
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        # Crop to the button row so a matching title behind the dialog cannot
        # be selected. Coordinates apply only to this fixed-size test desktop.
        image = subprocess.check_output(["import", "-window", "root", "-crop",
            f"330x18+{left}+{top}", "+repage", "-resize", "300%", "png:-"])
        output = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "7", "tsv"],
            input=image, capture_output=True, check=True).stdout.decode()
        words = list(csv.DictReader(io.StringIO(output), delimiter="\t"))
        if any("notes" in w["text"].lower() for w in words):
            matches = [w for w in words if w["text"].casefold() == title.split()[0].casefold()]
            if len(matches) == 1:
                word = matches[0]
                x = left + (int(word["left"]) + int(word["width"]) // 2) // 3
                y = top + (int(word["top"]) + int(word["height"]) // 2) // 3
                subprocess.run(["xdotool", "mousemove", str(x), str(y), "click", "1"], check=True)
                return
        time.sleep(0.15)
    raise RuntimeError(f"Could not identify the {title!r} button in the private picker")


if __name__ == "__main__":
    click_button(sys.argv[1])
