"""Verify background editing and saving in an unmodified Qt 6 editor."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from desktop_control.semantics import AccessibleRef, Gio, GLib, SemanticWindow, applications_for_pid, top_level_windows
from portal_capture_scope_smoke import private_lab
from window_chooser_driver import select_in_chooser

ORIGINAL = "Seed café 🎹\nSecond line"
REPLACEMENT = "A new score 🎼\nCafé 東京 🎹"


def edit_script(body):
    calls = [item for item in body["input"] if item.get("type") == "function_call_output"]
    step = len(calls)
    if step in (0, 2, 4):
        if step and tool_output(body, step - 1) != {"accepted": True}:
            raise RuntimeError("The editor rejected the previous action")
        return call_item(step, "window_observe", {})
    tree = tool_output(body, step - 1)
    expected = (ORIGINAL,) if step == 1 else (REPLACEMENT, REPLACEMENT + "\n")
    fields = [row for row in tree if row.get("text") in expected and "editable" in row]
    if len(fields) != 1:
        raise RuntimeError(f"Expected the complete editor text in one field, got {len(fields)} matches")
    if step == 1:
        return call_item(step, "window_set_text", {"editable": fields[0]["editable"], "text": REPLACEMENT})
    if step == 3:
        buttons = [row["button"] for row in tree if row.get("name") == "Save" and "button" in row]
        if len(buttons) != 1:
            raise RuntimeError(f"Expected a single Save button, got {len(buttons)}")
        return call_item(step, "window_press", {"button": buttons[0]})
    if step == 5:
        return message_item("The edited score is saved.")
    raise RuntimeError("Unexpected model call")


def document_root(pid, filename):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        roots = [(app, root) for app in applications_for_pid(pid) for root in top_level_windows(app)
                 if filename in root.get_name()]
        if len(roots) == 1:
            return roots[0]
        time.sleep(0.1)
    raise RuntimeError("FeatherPad did not expose its document window")


def focus_private_gnome_window(pid):
    from gnome_compositor_smoke import call
    from semantic_window_smoke import BINDING, BINDING_PATH, SHELL
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    deadline = time.monotonic() + 5
    while True:
        try:
            call(bus, SHELL, BINDING_PATH, BINDING, "FocusOnlyWindowOfProcess", "(u)", pid)
            focused, = call(bus, SHELL, BINDING_PATH, BINDING, "FocusedProcess")
            if focused == pid:
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Compositor focus stayed on PID {focused}, expected {pid}")
            time.sleep(0.05)
        except GLib.Error:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def run(directory, compositor_pid):
    private_lab(directory, compositor_pid)
    score = directory / "score.txt"
    score.write_text(ORIGINAL, encoding="utf-8")
    events = directory / "qt-foreground.jsonl"
    with ExitStack() as resources:
        def launch(command, env=None):
            process = resources.enter_context(subprocess.Popen(command, env=env))
            resources.callback(process.terminate)
            return process

        qt = launch([os.environ["DESKTOP_CONTROL_TEST_FEATHERPAD"], "--standalone", str(score)],
                    env={**os.environ, "QT_QPA_PLATFORM": "wayland", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1"})
        app, root = document_root(qt.pid, score.name)
        ref = AccessibleRef.from_node(root)
        fg = launch([sys.executable, "tests/gtk_pointer_fixture.py", str(events)])
        gnome = os.environ["XDG_CURRENT_DESKTOP"] == "GNOME"
        if gnome:
            focus_private_gnome_window(fg.pid)

        def focus_events():
            if not events.exists():
                return []
            return [line["active"] for line in map(json.loads, events.read_text().splitlines())
                    if line["kind"] == "focus"]

        deadline = time.monotonic() + 5
        while not gnome and (not focus_events() or not focus_events()[-1]):
            if fg.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("The independent foreground app did not acquire focus")
            time.sleep(0.05)
        baseline = len(focus_events())
        installed = os.environ.get("DESKTOP_CONTROL_TEST_WINDOW_COMMAND")
        observed = False
        def respond(body):
            nonlocal observed, baseline
            if installed and not observed:
                states = focus_events()
                if not states or not states[-1]:
                    raise RuntimeError("The foreground app did not recover focus after the operator approved the window")
                baseline = len(states)
                observed = True
            return edit_script(body)

        home = resources.enter_context(scripted_home(respond))
        command = ([installed, "--pid", str(qt.pid)] if installed else
                   [sys.executable, "-m", "desktop_control", "codex-window", str(qt.pid), "--window", ref.provider, ref.path])
        args = [*command, "--prompt", "Edit and save the open score."]
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              env={**os.environ, "CODEX_HOME": str(home)}) as host:
            try:
                if installed:
                    select_in_chooser(host.pid, score.name)
                stdout, stderr = host.communicate(timeout=30)
            finally:
                if host.poll() is None:
                    host.kill()
        if host.returncode or json.loads(stdout)["response"] != "The edited score is saved.":
            tree = SemanticWindow(app, ref).observe()
            controls = [(row["name"], row.get("text")) for row in tree if row["name"] == "Save" or row.get("text")]
            raise RuntimeError(f"The editor turn failed: {stderr}, observed {controls!r}")
        saved = score.read_text(encoding="utf-8")
        # FeatherPad can supply a terminal newline when saving a plain-text file.
        if saved not in (REPLACEMENT, REPLACEMENT + "\n"):
            raise RuntimeError(f"Unexpected saved document contents: {saved!r}")
        if gnome:
            from gnome_compositor_smoke import call
            from semantic_window_smoke import BINDING, BINDING_PATH, SHELL
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            focused, = call(bus, SHELL, BINDING_PATH, BINDING, "FocusedProcess")
            if focused != fg.pid:
                raise RuntimeError("Compositor focus moved away from the foreground app")
        if any(not active for active in focus_events()[baseline:]):
            raise RuntimeError("The foreground app lost focus during the turn")
        print("PASS: installed Codex edited multiline Unicode in background FeatherPad, activated "
              "its Save button, and produced the expected file while GTK retained focus", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
