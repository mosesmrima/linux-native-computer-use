"""Verify capture and explicit independent-input refusal for single-seat Electron."""
import sys
import time
from pathlib import Path

from electron_checks import check_frame

from desktop_control.compositor_trial import WindowGrant


def run(directory):
    grant = WindowGrant()
    try:
        grant.request()
        (directory / "approved").touch()
        deadline = time.monotonic() + 30
        while not (directory / "go").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("The independent foreground input driver did not start")
            time.sleep(0.1)

        for _ in range(3):
            frame, = grant.call("Capture")
            if not frame:
                raise RuntimeError("The selected Electron window did not supply a capture")
            image_path = directory / "electron.png"
            image_path.write_bytes(bytes(frame["png"]))
            check_frame(image_path)
            center = (frame["frame"], frame["width"] // 2, frame["height"] // 2)
            if grant.call("Click", "(sii)", center) != (False,):
                raise RuntimeError("Unexpected independent click result from Electron")
            time.sleep(0.2)
        if grant.call("Type", "(s)", ("test",)) != (False,):
            raise RuntimeError("Unexpected independent typing result from Electron")
        print("PASS: Electron capture verified and independent click and text refused", flush=True)
    finally:
        grant.call("Stop")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
