#!/usr/bin/python3
"""End-to-end: drive `linux-window` like an agent while acting as the human in the chooser.

Starts its own GNOME Calculator, runs `linux-window select --pid PID`, clicks that Calculator in the
native chooser through AT-SPI (the human's part), presses 2 4 × 7 = with observe/press, checks the
display reads 168, then releases and checks that access really ended. Run it through
tests/e2e_linux_window.sh, which also provides a disposable headless desktop for CI.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

KEYS = ("2", "4", "×", "7", "=")
EXPECTED = "168"
CLI = ("import sys; sys.path.insert(0, sys.argv.pop(1)); "
       "from desktop_control.window_cli import main; sys.exit(main(sys.argv[1:]))")


def linux_window_command(*args: str) -> list[str]:
    return [sys.executable, "-I", "-c", CLI, str(ROOT), *args]


def linux_window(env: dict[str, str], *args: str, check: bool = True) -> Any:
    done = subprocess.run(linux_window_command(*args), env=env, capture_output=True, text=True, timeout=90)
    if check and done.returncode:
        raise RuntimeError(f"linux-window {' '.join(args)} failed: {done.stderr.strip()}")
    return json.loads(done.stdout) if done.returncode == 0 else done.stderr.strip()


def children_of(pid: int) -> list[int]:
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[1]) == pid:
            found.append(int(stat.parent.name))
    return found


def wait_for_daemon(cli: subprocess.Popen, timeout: float = 20) -> int:
    """The session daemon is the select process's child until select returns."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for child in children_of(cli.pid):
            try:
                if b"daemon_main" in Path(f"/proc/{child}/cmdline").read_bytes():
                    return child
            except OSError:
                continue  # The child exited between listing and reading; select's exit is reported below.
        if cli.poll() is not None:
            raise RuntimeError(f"select exited early: {cli.stderr.read().strip()}")
        time.sleep(0.05)
    raise RuntimeError("The window session process did not start")


def start_calculator() -> subprocess.Popen:
    # A memory settings backend keeps the run from changing the user's Calculator preferences.
    env = {**os.environ, "GSETTINGS_BACKEND": "memory", "GTK_A11Y": "atspi"}
    calculator = subprocess.Popen(["gnome-calculator"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    from desktop_control.semantics import application_for_pid, top_level_windows

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if calculator.poll() is not None:
            raise RuntimeError("gnome-calculator exited at once (is another instance already running "
                               "on this session bus? It is single-instance)")
        try:
            if next(top_level_windows(application_for_pid(calculator.pid, timeout=2)), None) is not None:
                return calculator
        except (LookupError, RuntimeError):
            pass
        time.sleep(0.2)
    calculator.kill()
    raise RuntimeError("gnome-calculator did not expose an accessible window")


def select_as_human(env: dict[str, str], calculator: int, accessibility: str) -> dict[str, Any]:
    from window_chooser_driver import select_in_chooser

    cli = subprocess.Popen(linux_window_command("select", "--pid", str(calculator), "--accessibility", accessibility,
                                                "--timeout", "90", "--idle-minutes", "5"),
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        select_in_chooser(wait_for_daemon(cli), "Calculator")
        out, err = cli.communicate(timeout=90)
    except BaseException:
        cli.kill()
        raise
    if cli.returncode:
        raise RuntimeError(f"select failed: {err.strip()}")
    return json.loads(out)


def press(env: dict[str, str], key: str) -> None:
    rows = linux_window(env, "observe")
    handles = [row["button"] for row in rows if row.get("name") == key and "button" in row]
    if len(handles) != 1:
        raise RuntimeError(f"Expected one {key!r} button, found {len(handles)}")
    linux_window(env, "press", handles[0])


def displays(env: dict[str, str], expected: str, timeout: float = 8) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for row in linux_window(env, "observe"):
            if expected in ((row.get("name") or "").strip(), (row.get("text") or "").strip()):
                return True
        time.sleep(0.2)
    return False


def run(accessibility: str) -> None:
    calculator = start_calculator()
    env = dict(os.environ)
    released = False
    try:
        description = select_as_human(env, calculator.pid, accessibility)
        # Pin this run's session: other sessions may be active on a shared desktop.
        env["LINUX_WINDOW_SESSION"] = description["session_id"]
        assert description["pid"] == calculator.pid, description
        print(f"PASS: select returned session {description['session_id']} "
              f"({description['application']}, adapter {description['adapter']})", flush=True)
        status = linux_window(env, "status")
        assert status["active"] is True and status["session_id"] == description["session_id"], status
        for key in KEYS:
            press(env, key)
        if not displays(env, EXPECTED):
            raise RuntimeError(f"Calculator did not display {EXPECTED} after {' '.join(KEYS)}")
        print(f"PASS: pressed {' '.join(KEYS)} and the display reads {EXPECTED}", flush=True)
        assert linux_window(env, "release") == {"released": description["session_id"]}
        released = True
        error = linux_window(env, "observe", check=False)
        assert isinstance(error, str) and "not active" in error, error
        print("PASS: release ended access (observe now fails)", flush=True)
    finally:
        if not released and "LINUX_WINDOW_SESSION" in env:
            linux_window(env, "release", check=False)
        calculator.send_signal(signal.SIGTERM)
        try:
            calculator.wait(5)
        except subprocess.TimeoutExpired:
            calculator.kill()


def default_accessibility() -> str:
    from desktop_control.vercel_accessibility import agent_desktop_binary

    return "vercel" if agent_desktop_binary() else "atspi"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accessibility", choices=("vercel", "atspi", "auto", "default"), default="default",
                        help="adapter for select (default: vercel when agent-desktop is available, else atspi)")
    args = parser.parse_args()
    accessibility = default_accessibility() if args.accessibility == "default" else args.accessibility
    if args.accessibility == "default" and accessibility != "vercel":
        print("NOTE: no agent-desktop binary, falling back to --accessibility atspi; set "
              "DESKTOP_CONTROL_AGENT_DESKTOP to test the default Vercel adapter", flush=True)
    run(accessibility)


if __name__ == "__main__":
    main()
