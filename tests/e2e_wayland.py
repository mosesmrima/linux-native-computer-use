#!/usr/bin/python3
"""End-to-end linux-window on GNOME Wayland: every agent command, acting as the human where needed.

Run through tests/e2e_wayland.sh, which provides a disposable headless GNOME Shell (Wayland) with its
own session bus, AT-SPI, xdg-desktop-portal(-gnome) and PipeWire. Each step prints one line:

    PASS     the command worked (and its effect was verified where linux-window reports one)
    REFUSED  the command was refused as designed on Wayland, with a clear agent-readable reason
    FAIL     anything else; the run exits 1

The human's parts (the chooser, "Remember this app", the open confirmation, the portal's Share
Screen dialog, switching windows) are done through AT-SPI and a test-only shell extension.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from e2e_linux_window import displays, linux_window_command, press, start_calculator, wait_for_daemon  # noqa: E402
from wayland_human import focus_nothing, focus_window_of, focused_process, frame_rect, share_in_portal  # noqa: E402
from window_chooser_driver import allow_in_dialog, select_in_chooser  # noqa: E402

FIXTURE_TITLE = "Linux window actions fixture"
CALCULATOR_ID = "org.gnome.Calculator.desktop"
SHADOW_MARGIN = 80  # client-side decoration shadow on each side of a GTK window
RESULTS: list[tuple[str, str, str]] = []


class Refused(Exception):
    """linux-window exited 1 with this message."""


def lw(env: dict[str, str], *args: str) -> Any:
    done = subprocess.run(linux_window_command(*args), env=env, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise Refused(done.stderr.strip())
    return json.loads(done.stdout)


def record(label: str, outcome: str, detail: Any) -> None:
    text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
    RESULTS.append((label, outcome, text))
    print(f"{outcome}: {label}: {text[:400]}", flush=True)


def expect_ok(label: str, action: Callable[[], Any], check: Callable[[Any], bool] = lambda _r: True) -> Any:
    try:
        result = action()
    except (Refused, RuntimeError, LookupError, AssertionError, OSError, subprocess.SubprocessError) as error:
        record(label, "FAIL", f"{type(error).__name__}: {error}")
        return None
    record(label, "PASS" if check(result) else "FAIL", result)
    return result


def expect_refusal(label: str, action: Callable[[], Any], *reasons: str) -> None:
    """A refusal must explain itself: its message must contain one of the given reasons."""
    try:
        result = action()
    except Refused as error:
        message = str(error)
        record(label, "REFUSED" if any(reason in message for reason in reasons) else "FAIL", message)
        return
    except (RuntimeError, LookupError, OSError, subprocess.SubprocessError) as error:
        record(label, "FAIL", f"{type(error).__name__}: {error}")
        return
    record(label, "FAIL", {"expected a refusal, got": result})


def verified(result: Any) -> bool:
    return isinstance(result, dict) and result.get("effect", {}).get("verified") is True


def handle(env: dict[str, str], *, name: str | None = None, role: str | None = None, prefix: bool = False) -> str:
    def named(row: dict) -> bool:
        text = row.get("name") or ""
        return name is None or (text.startswith(name) if prefix else text == name)

    rows = [row for row in lw(env, "observe") if row.get("handle") and named(row)
            and (role is None or row.get("role") == role)]
    if not rows:
        raise LookupError(f"no observed row name={name!r} role={role!r}")
    return rows[0]["handle"]


def act(env: dict[str, str], command: str, *extra: str, **where: Any) -> Any:
    return lw(env, command, handle(env, **where), *extra)


def act_on_first_offering(env: dict[str, str], command: str, *extra: str) -> Any:
    """Run command on the first observed row that lists it among its actions."""
    rows = [row for row in lw(env, "observe") if command in (row.get("actions") or ()) and row.get("handle")]
    if not rows:
        raise LookupError(f"no observed row offers {command}")
    return {"row": rows[0].get("name") or rows[0].get("role"), **lw(env, command, rows[0]["handle"], *extra)}


# -- selecting -----------------------------------------------------------------------------------

def select(env: dict[str, str], pid: int, label: str, accessibility: str, *, remember: bool = False) -> dict:
    cli = subprocess.Popen(linux_window_command("select", "--pid", str(pid), "--accessibility", accessibility,
                                                "--timeout", "90", "--idle-minutes", "10"),
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        select_in_chooser(wait_for_daemon(cli), label, remember=remember)
        out, err = cli.communicate(timeout=90)
    except BaseException:
        cli.kill()
        raise
    if cli.returncode:
        raise Refused(err.strip())
    return json.loads(out)


def png_size(path: str) -> tuple[int, int]:
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    keep = os.environ.get("LW_WAYLAND_SCRATCH")
    if keep:  # tests/e2e_wayland.sh copies these out with LW_WAYLAND_KEEP_LOGS
        (Path(keep) / f"shot-{len(RESULTS):02d}.png").write_bytes(data)
    return struct.unpack(">II", data[16:24])


def screenshot_as_human(env: dict[str, str], window_label: str, button: str = "Share") -> dict:
    """screenshot opens the portal dialog once per grant; the human picks the same window."""
    helper = threading.Thread(target=lambda: _share_quietly(window_label, button), daemon=True)
    helper.start()
    result = lw(env, "screenshot")
    helper.join(1)
    return with_png(result)


def with_png(result: dict) -> dict:
    return {**result, "png": png_size(result["path"])}


def fits_window(result: dict, pid: int, title: str, shadow: int = SHADOW_MARGIN) -> bool:
    """The PNG shows the shared window (plus at most its shadow), not a monitor-sized canvas."""
    _x, _y, width, height = frame_rect(pid, title)
    png_width, png_height = result["png"]
    return (result["source"] == "portal" and width <= png_width <= width + 2 * shadow
            and height <= png_height <= height + 2 * shadow)


def _share_quietly(window_label: str, button: str) -> None:
    try:
        share_in_portal(window_label, button=button)
    except RuntimeError as error:
        print(f"NOTE: {error}", flush=True)


# -- scenarios -----------------------------------------------------------------------------------

def calculator_flow(base: dict[str, str], accessibility: str) -> None:
    calculator = start_calculator()
    env = dict(base)
    try:
        described = expect_ok("select Calculator (chooser, Remember this app)",
                              lambda: select(env, calculator.pid, "Calculator", accessibility, remember=True),
                              lambda r: r["pid"] == calculator.pid)
        if described is None:
            return
        env["LINUX_WINDOW_SESSION"] = described["session_id"]
        expect_ok("status", lambda: lw(env, "status"), lambda r: r["active"] is True)
        expect_ok("sessions", lambda: lw(env, "sessions"), lambda r: described["session_id"] in r["sessions"])
        expect_ok("observe lists Calculator buttons", lambda: [r["name"] for r in lw(env, "observe")
                                                                if r.get("button")][:8], bool)
        expect_ok("press 2 4 × 7 = (display reads 168)",
                  lambda: [press(env, key) for key in ("2", "4", "×", "7", "=")] and displays(env, "168"), bool)
        expect_ok("press reports a verified effect", lambda: act(env, "press", name="1"), verified)
        expect_ok("click (element action) reports a verified effect", lambda: act(env, "click", name="7"), verified)
        expect_ok("wait --text", lambda: lw(env, "wait", "--text", "17", "--timeout", "3"), lambda r: r["matched"])
        expect_ok("the person switches away from every window", lambda: switch_away(calculator.pid))
        key_refusal(env, accessibility, "key while the window is in the background", "escape", "active window")
        expect_ok("screenshot via the ScreenCast portal (human shares the window)",
                  lambda: screenshot_as_human(env, "Calculator"), lambda r: fits_window(r, calculator.pid, "Calculator"))
        expect_ok("second screenshot reuses the cast (no dialog)", lambda: with_png(lw(env, "screenshot")),
                  lambda r: fits_window(r, calculator.pid, "Calculator"))
        expect_ok("screenshot --max-width 200", lambda: with_png(lw(env, "screenshot", "--max-width", "200")),
                  lambda r: r["png"][0] == 200 == r["width"])
        expect_refusal("screenshot --backend x11 on Wayland", lambda: lw(env, "screenshot", "--backend", "x11"),
                       "x11")
        expect_ok("the person switches to Calculator", lambda: switch_to(calculator.pid, "Calculator"))
        key_step(env, accessibility, "key escape with Calculator focused", "escape")
        key_refusal(env, accessibility, "key alt+tab (desktop shortcut)", "alt+tab", "desktop shortcut")
        expect_ok("release", lambda: lw(env, "release"), lambda r: r == {"released": described["session_id"]})
        expect_refusal("observe after release", lambda: lw(env, "observe"), "not active")
        env.pop("LINUX_WINDOW_SESSION")
        remembered_flow(env, accessibility)
    finally:
        stop(calculator)


def switch_to(pid: int, title: str, timeout: float = 5) -> int:
    focus_window_of(pid, title)
    deadline = time.monotonic() + timeout
    while focused_process() != pid:
        if time.monotonic() > deadline:
            raise RuntimeError(f"process {pid} did not get the focus")
        time.sleep(0.1)
    time.sleep(0.3)  # let the toolkit report the window active
    return pid


def switch_away(pid: int, timeout: float = 5) -> int:
    focus_nothing()
    deadline = time.monotonic() + timeout
    while focused_process() == pid:
        if time.monotonic() > deadline:
            raise RuntimeError(f"process {pid} kept the focus")
        time.sleep(0.1)
    time.sleep(0.3)
    return focused_process()


def key_refusal(env: dict[str, str], accessibility: str, label: str, combo: str, reason: str) -> None:
    expect_refusal(label, lambda: lw(env, "key", combo), reason if accessibility == "vercel" else "atspi adapter")


def key_step(env: dict[str, str], accessibility: str, label: str, combo: str) -> None:
    """A focused-window key: delivered by agent-desktop, or refused with a reason that names the cause."""
    if accessibility != "vercel":
        key_refusal(env, accessibility, label, combo, "")
        return
    try:
        result = lw(env, "key", combo)
    except Refused as error:
        message = str(error)
        clear = "agent-desktop press did not complete" in message or "Wayland" in message
        record(label, "REFUSED" if clear else "FAIL", message)
        return
    record(label, "PASS" if result.get("accepted") else "FAIL", result)


def remembered_flow(env: dict[str, str], accessibility: str) -> None:
    grants = expect_ok("grants lists the remembered Calculator", lambda: lw(env, "grants")["grants"],
                       lambda r: any(g.get("app") for g in r))
    if not grants:
        return
    app = grants[0]["app"]
    described = expect_ok(f"select --app {app} (no chooser)",
                          lambda: lw(env, "select", "--app", app, "--accessibility", accessibility,
                                     "--timeout", "30"),
                          lambda r: r.get("chooser") is False)
    if described:
        lw({**env, "LINUX_WINDOW_SESSION": described["session_id"]}, "release")
    expect_ok("grants --revoke", lambda: lw(env, "grants", "--revoke", app), lambda r: bool(r["revoked"]))


def fixture_flow(base: dict[str, str], accessibility: str) -> None:
    fixture = subprocess.Popen([sys.executable, str(ROOT / "tests/gtk_actions_fixture.py")], env=base,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    env = dict(base)
    try:
        fixture.stdout.readline()
        time.sleep(1)
        described = expect_ok("select the GTK actions fixture",
                              lambda: select(env, fixture.pid, FIXTURE_TITLE, accessibility))
        if described is None:
            return
        env["LINUX_WINDOW_SESSION"] = described["session_id"]
        expect_ok("toggle switch", lambda: act(env, "toggle", name="Wi-Fi"), verified)
        expect_ok("uncheck switch", lambda: act(env, "uncheck", name="Wi-Fi"), verified)
        expect_ok("set-value slider", lambda: act(env, "set-value", "40", name="Volume"), verified)
        expect_ok("set-value spin button", lambda: act(env, "set-value", "3", name="Copies"), verified)
        expect_ok("clear field", lambda: act(env, "clear", name="Name", role="text"), verified)
        expect_ok("set-text field", lambda: act(env, "set-text", "wayland", name="Name", role="text"), verified)
        expect_ok("expand", lambda: act(env, "expand", name="Advanced"), verified)
        expect_ok("collapse", lambda: act(env, "collapse", name="Advanced", prefix=True), verified)
        expect_ok("select-option tab list", lambda: act(env, "select-option", "Network", role="page tab list"),
                  verified)
        expect_ok("scroll the list", lambda: act_on_first_offering(env, "scroll", "--amount", "5"), verified)
        if accessibility == "vercel":
            expect_refusal("select-option GTK 4 drop-down (needs its popover)",
                           lambda: act(env, "select-option", "Blue", role="combo box"), "POLICY_DENIED")
        expect_ok("press opens a dialog", lambda: act(env, "press", name="Save as"))
        expect_ok("wait --surface dialog", lambda: lw(env, "wait", "--surface", "dialog", "--timeout", "5"),
                  lambda r: r["matched"])
        expect_ok("set-text in the dialog and press Save", lambda: dialog_save(env), verified)
        expect_ok("wait --surface dialog --gone",
                  lambda: lw(env, "wait", "--surface", "dialog", "--gone", "--timeout", "5"), lambda r: r["matched"])
        if accessibility == "vercel":
            expect_refusal("click popover toggle (would need the pointer)",
                           lambda: act(env, "click", role="toggle button"), "POLICY_DENIED")
        else:
            expect_ok("click popover toggle (AT-SPI action opens it)", lambda: act(env, "click", role="toggle button"),
                      verified)
        expect_ok("the person switches to the fixture", lambda: switch_to(fixture.pid, FIXTURE_TITLE))
        key_step(env, accessibility, "key ctrl+a with the fixture focused", "ctrl+a")
        expect_ok("screenshot of the fixture via the portal",
                  lambda: screenshot_as_human(env, FIXTURE_TITLE), lambda r: fits_window(r, fixture.pid, FIXTURE_TITLE))
        expect_ok("release", lambda: lw(env, "release"))
    finally:
        stop(fixture)


def dialog_save(env: dict[str, str]) -> Any:
    field = next(r["editable"] for r in lw(env, "observe") if r.get("editable") and r.get("text") == "untitled.txt")
    lw(env, "set-text", field, "report.txt")
    return act(env, "press", name="Save")


def open_flow(base: dict[str, str], accessibility: str) -> None:
    env = dict(base)
    expect_ok("apps lists Calculator", lambda: lw(env, "apps")["apps"],
              lambda r: any(app["id"] == CALCULATOR_ID for app in r))
    cli = subprocess.Popen(linux_window_command("open", CALCULATOR_ID, "--accessibility", accessibility,
                                                "--timeout", "90"),
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    opened = None
    try:
        def human_allows_and_picks() -> dict:
            allow_in_dialog(cli.pid)
            select_in_chooser(wait_for_daemon(cli, timeout=40), "Calculator")
            out, err = cli.communicate(timeout=90)
            if cli.returncode:
                raise Refused(err.strip())
            return json.loads(out)
        opened = expect_ok("open (operator allows, then picks the window)", human_allows_and_picks,
                           lambda r: r["opened"]["id"] == CALCULATOR_ID)
    finally:
        if cli.poll() is None:
            cli.kill()
    if opened:
        session_env = {**env, "LINUX_WINDOW_SESSION": opened["session_id"]}
        expect_ok("observe the opened app", lambda: len(lw(session_env, "observe")), bool)
        expect_refusal("screenshot when the person cancels the Share Screen dialog",
                       lambda: screenshot_as_human(session_env, "Calculator", "Cancel"), "cancelled or denied")
        expect_refusal("screenshot again in that session (never re-prompts)", lambda: lw(session_env, "screenshot"),
                       "stay off until a new select")
        expect_ok("release the opened app", lambda: lw(session_env, "release"))
        os.kill(opened["opened"]["pid"], signal.SIGTERM)


def stop(process: subprocess.Popen) -> None:
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        process.kill()


def summary() -> int:
    failed = [label for label, outcome, _ in RESULTS if outcome == "FAIL"]
    refused = [label for label, outcome, _ in RESULTS if outcome == "REFUSED"]
    print(f"SUMMARY: {len(RESULTS) - len(failed) - len(refused)} passed, {len(refused)} refused as designed, "
          f"{len(failed)} failed", flush=True)
    for label in failed:
        print(f"FAILED: {label}", flush=True)
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--accessibility", choices=("vercel", "atspi"), default=None,
                        help="adapter (default: vercel when agent-desktop is available, else atspi)")
    parser.add_argument("--only", choices=("calculator", "fixture", "open"), action="append")
    args = parser.parse_args()
    if os.environ.get("LW_WAYLAND_INNER") != "1":
        raise SystemExit("Run through tests/e2e_wayland.sh (it provides the private Wayland desktop)")
    from desktop_control.vercel_accessibility import agent_desktop_binary

    accessibility = args.accessibility or ("vercel" if agent_desktop_binary() else "atspi")
    print(f"e2e-wayland: adapter {accessibility}", flush=True)
    base = {**os.environ, "GSETTINGS_BACKEND": "memory"}
    flows = {"calculator": calculator_flow, "fixture": fixture_flow, "open": open_flow}
    for name in args.only or flows:
        flows[name](base, accessibility)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
