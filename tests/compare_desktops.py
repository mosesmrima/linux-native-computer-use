#!/usr/bin/python3
"""Run four isolated desktop arms serially; keep results after independent pixel verification."""
import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def verify_monitor(directory, desktop, ocr):
    monitor = "monitor.mp4" if desktop == "GNOME" else "desktop.mp4"
    if desktop == "GNOME":
        button = "180:65:230:220"
        field = "535:660:0:60"
    else:
        button = "180:65:185:175"
        field = "450:550:0:50"
    for phrase, crop, contrast, mode in (
        ("confirm 12", button, "format=gray,negate,", "7"),
        ("venue confirmed for friday", field, "", "11"),
    ):
        image = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-sseof", "-1",
            "-i", str(directory / monitor), "-vf", f"crop={crop},{contrast}scale=iw*3:ih*3",
            "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-"])
        text = subprocess.run([ocr, "stdin", "stdout", "--psm", mode], input=image,
                              check=True, capture_output=True).stdout.decode().casefold()
        if phrase not in text:
            raise RuntimeError(f"Independent monitor did not render {phrase!r} in {directory}: {text!r}")


def run(args):
    rows = []
    for desktop, arm in (("GNOME", "vercel"), ("GNOME", "routed"), ("KDE", "routed"), ("KDE", "vercel")):
        runner = args.gnome_runner if desktop == "GNOME" else args.kde_runner
        print(f"Running {desktop} {arm}", flush=True)
        env = {**os.environ, "COMPOSITOR_COMPARISON": arm, "DESKTOP_CONTROL_AGENT_DESKTOP": str(args.agent_desktop)}
        for key in ("COMPOSITOR_ELECTRON", "COMPOSITOR_ELECTRON_SIBLING", "COMPOSITOR_SIGNED_IN", "COMPOSITOR_TRIAL_CASE"):
            env.pop(key, None)
        result = subprocess.run([str(runner)], cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=320)
        if result.returncode:
            raise RuntimeError(f"Private desktop failed: {result.stdout}")
        line = next(line for line in result.stdout.splitlines() if line.startswith("Private test files and recording in "))
        directory = Path(line.removeprefix("Private test files and recording in "))
        verify_monitor(directory, desktop, args.tesseract)
        row = json.loads((directory / "comparison.json").read_text())
        row["foreground_characters"] = (directory / ("user-text" if desktop == "GNOME" else "peer-text")).stat().st_size
        row["foreground_retained_focus"] = True  # Both checks are required by the successful desktop runner.
        row["monitor_ocr"] = ["Confirm 12", "venue confirmed for friday"]
        row["median_observe_and_act_ms"] = round(statistics.median(s["observe_and_act_ms"] for s in row["samples"]), 2)
        rows.append(row)
        print(f"{directory}: {row['foreground_characters']} foreground characters, independent screen verified", flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=args.output.parent, delete=False) as output:
        json.dump({"schema": 1, "rows": rows}, output, indent=2)
        output.write("\n")
    os.replace(output.name, args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-desktop", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--gnome-runner", type=Path, default=ROOT / "tests/compositor-seat/run-gnome.sh")
    parser.add_argument("--kde-runner", type=Path, default=ROOT / "tests/compositor-seat/run-kwin.sh")
    parser.add_argument("--tesseract", default=shutil.which("tesseract") or "tesseract")
    run(parser.parse_args())
