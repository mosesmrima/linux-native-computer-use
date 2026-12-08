#!/usr/bin/env python3
"""Live check of the broader linux-window actions on tests/gtk_actions_fixture.py.

Run from a source checkout inside a desktop session (it acts as the operator in the chooser):
    DESKTOP_CONTROL_AGENT_DESKTOP=/path/to/agent-desktop /usr/bin/python3 tests/gnome_window_actions.py
It starts its own fixture, prints one line per step, and kills only the processes it started.
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from window_chooser_driver import select_in_chooser  # noqa: E402

CLI = [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); "
       "from desktop_control.window_cli import main; sys.exit(main(sys.argv[1:]))", str(ROOT)]
ADAPTER = os.environ.get("LW_ADAPTER", "vercel")


def lw(*args, check=True):
    proc = subprocess.run([*CLI, *args], capture_output=True, text=True, timeout=90)
    if check and proc.returncode:
        raise RuntimeError(f"linux-window {' '.join(args)}: {proc.stderr.strip()}")
    return json.loads(proc.stdout) if proc.returncode == 0 else proc.stderr.strip()


def row(tree, *, name=None, role=None):
    # A trailing "*" matches a name prefix (GTK 4 expanders append their content to the name).
    def named(row_name):
        row_name = row_name or ""
        return name is None or (row_name.startswith(name[:-1]) if name.endswith("*") else row_name == name)
    found = [r for r in tree if named(r.get("name"))
             and (role is None or r["role"] == role)]
    if not found:
        raise LookupError(f"no row name={name!r} role={role!r}")
    return found[0]


def step(label, func):
    try:
        print(f"PASS {label}: {json.dumps(func(), ensure_ascii=False)[:300]}", flush=True)
    except (RuntimeError, LookupError, KeyError) as error:
        print(f"FAIL {label}: {error}", flush=True)


def status_text():
    return next(r["name"] for r in lw("observe") if (r["name"] or "").startswith(
        ("status", "feature", "wifi", "colour", "volume", "saved", "save ", "about")))


def act(command, name=None, role=None, *extra):
    target = row([r for r in lw("observe") if r.get("handle")], name=name, role=role)
    return {"actions": target.get("actions"), "result": lw(command, target["handle"], *extra, check=False),
            "status": status_text()}


def scenario():
    step("observe lists generic actions", lambda: [(r["name"], r.get("actions")) for r in lw("observe")
                                                    if r.get("actions")][:12])
    step("toggle switch", lambda: act("toggle", "Wi-Fi", "check box"))
    step("uncheck switch", lambda: act("uncheck", "Wi-Fi", "check box"))
    step("check GTK4 checkbox (expected unsupported)", lambda: row(lw("observe"), name="Enable feature").get("actions"))
    step("set-value slider", lambda: act("set-value", "Volume", None, "40"))
    step("set-value spin", lambda: act("set-value", "Copies", None, "3"))
    step("clear field", lambda: act("clear", "Name", "text"))
    step("expand", lambda: act("expand", "Advanced", None))
    step("collapse", lambda: act("collapse", "Advanced*", None))
    step("select-option tab", lambda: act("select-option", None, "page tab list", "Network"))
    step("select-option dropdown", lambda: act("select-option", "Red", "combo box", "Blue"))
    step("scroll list", lambda: act("scroll", None, "scroll pane", "--direction", "down", "--amount", "5"))
    step("wait text present", lambda: lw("wait", "--text", "Network page", "--timeout", "2"))
    step("wait text absent (timeout)", lambda: lw("wait", "--text", "no such text", "--timeout", "1"))
    step("open dialog via press", lambda: act("press", "Save as", None))
    step("wait dialog", lambda: lw("wait", "--surface", "dialog", "--timeout", "5"))
    step("observe dialog rows", lambda: [(r["name"], r.get("surface"), r.get("actions"))
                                         for r in lw("observe") if r.get("surface") or r["name"] in ("Save", "Cancel")])
    step("set-text and save in dialog", _dialog_save)
    step("wait dialog gone", lambda: lw("wait", "--surface", "dialog", "--gone", "--timeout", "5"))
    step("key escape", lambda: lw("key", "escape", check=False))
    step("popover click (headless refusal expected)", lambda: act("click", None, "toggle button"))


def _dialog_save():
    tree = lw("observe")
    dialog_fields = [r for r in tree if r.get("editable") and r.get("text") == "untitled.txt"]
    lw("set-text", dialog_fields[0]["editable"], "report.txt")
    save = row(lw("observe"), name="Save")
    return {"press": lw("press", save["button"]), "status": status_text()}


def watch_daemon(pid, session):
    """Report if the session daemon exits or its socket disappears while the scenario runs."""
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "native-linux-computer-use"

    def run():
        # Hold the log open: the daemon unlinks it when it ends, but an open descriptor still reads it.
        with open(base / f"{session}.log") as log:
            while Path(f"/proc/{pid}").exists():
                if not (base / f"{session}.sock").exists():
                    print(f"NOTE socket of live daemon {pid} disappeared", flush=True)
                    return
                time.sleep(0.05)
            time.sleep(0.2)
            print(f"NOTE daemon {pid} exited; log: {log.read()[-1500:]!r}", flush=True)

    threading.Thread(target=run, daemon=True).start()


def select_window(pid, label):
    """Run select for one process and act as the operator; returns the session ID."""
    select = subprocess.Popen([*CLI, "select", "--pid", str(pid), "--accessibility", ADAPTER],
                              stdout=subprocess.PIPE, text=True)
    children = []
    for _ in range(100):
        children = subprocess.run(["pgrep", "-P", str(select.pid)], capture_output=True, text=True).stdout.split()
        if children:
            break
        time.sleep(0.1)
    time.sleep(1)
    select_in_chooser(int(children[0]), label)
    described = json.loads(select.communicate(timeout=60)[0])
    watch_daemon(int(children[0]), described["session_id"])
    print("selected", described, flush=True)
    return described["session_id"]


def calculator_checks(session):
    """The calculator was selected first, so the fixture (opened later) holds the focus."""
    os.environ["LINUX_WINDOW_SESSION"] = session
    step("calculator buttons list click", lambda: [(r["name"], r["actions"]) for r in lw("observe")
                                                   if r["name"] in ("2", "×") and r.get("actions")])
    step("key refused for a background window", lambda: lw("key", "escape", check=False))
    step("click calculator 7", lambda: lw("click", row([r for r in lw("observe") if r.get("handle")],
                                                       name="7")["handle"]))
    step("wait for 7", lambda: lw("wait", "--text", "7", "--timeout", "3"))


def main():
    # A second session (the calculator) also guards against unscoped "release" calls from other
    # programs, which act on the only active session.
    calculator = subprocess.Popen(["gnome-calculator"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fixture = None
    sessions = []
    try:
        time.sleep(3)
        sessions.append(select_window(calculator.pid, "Calculator"))
        fixture = subprocess.Popen([sys.executable, str(ROOT / "tests/gtk_actions_fixture.py")],
                                   stdout=subprocess.PIPE, text=True)
        fixture.stdout.readline()
        time.sleep(1)
        sessions.append(select_window(fixture.pid, "Linux window actions fixture"))
        os.environ["LINUX_WINDOW_SESSION"] = sessions[1]  # never depend on other sessions
        scenario()
        calculator_checks(sessions[0])
    finally:
        for session in sessions:
            os.environ["LINUX_WINDOW_SESSION"] = session
            print("release", lw("release", check=False), flush=True)
        for process in (fixture, calculator):
            if process is not None:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
