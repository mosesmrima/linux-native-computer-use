"""Drive a background Codex turn while a separate simulated KDE user types."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from desktop_control.semantics import AccessibleRef, SemanticWindow, application_for_pid
from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from kde_portal_remote_smoke import approve
from window_chooser_driver import select_in_chooser
from portal_capture_scope_smoke import private_lab
from semantic_window_smoke import button, find_window, labels

SENTENCE = "one window stays focused " * 6


def wait_until(predicate, failure, timeout=10):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise RuntimeError(failure)
        time.sleep(0.025)


def text_peer(directory):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    def activate(app):
        window = Gtk.ApplicationWindow(application=app, title="Foreground typing")
        entry = Gtk.Entry()
        window.set_child(entry)
        window.set_default_size(600, 100)
        def record(*_args):
            print(json.dumps([time.monotonic(), window.is_active(), entry.get_text()]), file=log)

        entry.connect("changed", record)
        window.connect("notify::is-active", record)
        window.present()
        entry.grab_focus()

    app = Gtk.Application(application_id="org.example.ForegroundTyping")
    app.connect("activate", activate)
    with (directory / "foreground.jsonl").open("w", buffering=1) as log:
        app.run([])


def simulate_typing(directory):
    # This process alone receives keyboard access to the disposable KWin seat.
    from desktop_control import _native_eis
    from desktop_control.portal import DesktopPortal

    with DesktopPortal().start(devices=1, sources=None, prompt_timeout=22) as session:
        fd = session.connect_eis()
        try:
            sender = _native_eis.open(fd)
        finally:
            os.close(fd)
        (directory / "typist-ready").touch()
        wait_until((directory / "type-now").exists, "No background turn started", 30)
        for char in SENTENCE:
            code, shift = _native_eis.resolve_key(sender, ord(char))
            assert not shift
            _native_eis.emit(sender, "key", code, 1)
            _native_eis.emit(sender, "key", code, 0)
            time.sleep(0.022)


def events(directory):
    file = directory / "foreground.jsonl"
    return [json.loads(line) for line in file.read_text().splitlines() if line.endswith("]")] if file.exists() else []


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    if not backend.endswith(".kde"):
        raise RuntimeError("Run this test in its disposable KDE runner")
    from desktop_control.vercel_accessibility import VercelWindow
    from desktop_control.window_access import WindowAccessSession

    with ExitStack() as processes:
        def launch(args, *, executable=sys.executable, **kwargs):
            process = processes.enter_context(subprocess.Popen([executable, *args], **kwargs))
            processes.callback(process.terminate)
            return process

        fixture = launch(["tests/gtk_semantic_fixture.py"], stdout=subprocess.PIPE, text=True)
        if fixture.stdout.readline().strip() != "semantic-fixture-ready":
            raise RuntimeError("The two-window application did not start")
        app = application_for_pid(fixture.pid)
        left = AccessibleRef.from_node(find_window(app, "left"))
        right = AccessibleRef.from_node(find_window(app, "right"))
        typist = launch([__file__, "--typist", str(directory), str(compositor_pid)])
        approve(backend)
        wait_until((directory / "typist-ready").exists, "The simulated user did not receive its keyboard")
        launch([__file__, "--peer", str(directory), str(compositor_pid)])
        wait_until(lambda: any(active for _, active, _ in events(directory)), "The typing window did not get focus")

        presses = []
        def model(body):
            step = len([v for v in body["input"] if v.get("type") == "function_call_output"])
            if step == 0:
                exposed = {x.get("name", x.get("type")) for x in body["tools"]}
                if exposed - {"request_user_input"} != {"window_observe", "window_press", "window_set_text"}:
                    raise RuntimeError(f"Unexpected desktop tools: {exposed}")
                return call_item(step, "window_observe", {})
            if step == 1:
                tree = tool_output(body, 0)
                assert "left pending" in labels(tree) and "right pending" not in labels(tree)
                apply, = (control for control in tree if control.get("name") == "Apply" and "button" in control)
                if apply.get("action_backend") != "vercel":
                    raise RuntimeError("This GTK test requires a Vercel-dispatched action")
                (directory / "type-now").touch()
                wait_until(lambda: any(text for _, _, text in events(directory)), "No foreground typing started")
                presses.append(time.monotonic())
                return call_item(step, "window_press", {"button": apply["button"]})
            if step == 2:
                if tool_output(body, 1) != {"accepted": True}:
                    raise RuntimeError("Codex could not activate Apply")
                presses.append(time.monotonic())
                return call_item(step, "window_observe", {})
            if step == 3 and "left applied" in labels(tool_output(body, 2)):
                return message_item("Target verified")
            raise RuntimeError(f"Unexpected test-provider request at {step}")

        with scripted_home(model) as home:
            installed = os.environ.get("DESKTOP_CONTROL_TEST_WINDOW_COMMAND")
            command = (["--pid", str(fixture.pid)] if installed else
                       ["-m", "desktop_control", "codex-window", str(fixture.pid), "--accessibility", "vercel",
                        "--codex", os.environ["DESKTOP_CONTROL_TEST_CODEX"]])
            proc = launch([*command, "--prompt", "Apply in the approved window"], executable=installed or sys.executable,
                          env={**os.environ, "CODEX_HOME": str(home)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            select_in_chooser(proc.pid, left.path)
            stdout, stderr = proc.communicate(timeout=35)
            if proc.returncode or json.loads(stdout)["response"] != "Target verified":
                raise RuntimeError(f"Codex target turn failed: {stderr}")
        assert typist.wait(timeout=10) == 0
        wait_until(lambda: events(directory)[-1][2] == SENTENCE, "The focused text field did not receive the complete sentence")
        focus = events(directory)
        started = next(i for i, (_, _, text) in enumerate(focus) if text)
        if not all(active for _, active, _ in focus[started:]):
            raise RuntimeError("The foreground editor lost focus during typing")
        if not focus[started][0] <= presses[0] <= presses[1] <= focus[-1][0]:
            raise RuntimeError("The background action was outside the foreground typing interval")
        peer = SemanticWindow(app, right)
        if "right pending" not in labels(peer.observe()):
            raise RuntimeError("The same-title sibling received the background action")

        with WindowAccessSession(app, right) as session:
            owner = VercelWindow(app, right, check_authority=session.require_open)
            processes.callback(owner.close)
            handle = button(owner.observe(), "Apply")
            stop_command = ["stop", session.id] if installed else ["-m", "desktop_control", "stop-window", session.id]
            stop = launch(stop_command, executable=installed or sys.executable, stdout=subprocess.PIPE, text=True)
            def stopped():
                try:
                    session.require_open()
                except PermissionError:
                    return True
                return False
            wait_until(stopped, "The user Stop action failed")
            assert stop.wait(timeout=5) == 0
            for request in (lambda: owner.press_button(handle), owner.observe):
                try:
                    request()
                except (LookupError, PermissionError, RuntimeError):
                    continue
                raise RuntimeError("Revoked window access survived Stop")
            if "right pending" not in labels(peer.observe()):
                raise RuntimeError("A revoked action reached the peer")

        selected_session = processes.enter_context(WindowAccessSession(app, left))
        scoped = VercelWindow(app, left, check_authority=selected_session.require_open)
        processes.callback(scoped.close)
        sibling_scope = VercelWindow(app, right)
        processes.callback(sibling_scope.close)
        foreign_button = button(sibling_scope.observe(), "Apply")
        scoped.observe()
        try:
            scoped.press_button(foreign_button)
        except LookupError:
            pass
        else:
            raise RuntimeError("The approved window accepted a sibling's button handle")
        old_button = button(scoped.observe(), "Apply")
        target = SemanticWindow(app, left)
        target.press_button(button(target.observe(), "Close this window"))
        peer.press_button(button(peer.observe(), "Open replacement"))
        replacement = AccessibleRef.from_node(find_window(app, "replacement"))
        assert replacement != left
        for request in (lambda: scoped.press_button(old_button), scoped.observe):
            try:
                request()
            except (LookupError, PermissionError, ValueError, RuntimeError):
                continue
            raise RuntimeError("A closed target remained reachable")
        print(f"PASS: Codex invoked Vercel Apply on the background target while a focused GTK entry received all "
              f"{len(SENTENCE)} characters through the private KDE seat. Its same-title sibling stayed pending; "
              "Stop refused further reads and actions, and a new same-title window could not redeem the old handle.", flush=True)


if __name__ == "__main__":
    if sys.argv[1] in ("--peer", "--typist"):
        private_lab(Path(sys.argv[2]), int(sys.argv[3]))
        (text_peer if sys.argv[1] == "--peer" else simulate_typing)(Path(sys.argv[2]))
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]))
