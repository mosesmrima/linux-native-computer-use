"""Run the real Codex host against Calculator while a different app receives typing."""

import json
import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from gi.repository import Gio

from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from desktop_control.semantics import Atspi, activate_button_element, application_for_pid, elements
from gnome_calculator_smoke import EXPRESSION, displayed_texts
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window


def typing_app(output):
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    app = Gtk.Application(application_id="org.example.NativeForegroundTyping")
    def activate(application):
        window = Gtk.ApplicationWindow(application=application, title="Foreground typing")
        entry = Gtk.Entry()
        entry.connect("changed", lambda field: output.write_text(field.get_text()))
        window.set_child(entry)
        window.present()
        entry.grab_focus()

    app.connect("activate", activate)
    return app.run([])


def launch(stack, command, **options):
    child = stack.enter_context(subprocess.Popen(command, **options))
    stack.callback(child.terminate)
    return child


def approve_calculator(host_pid, calc_pid):
    chooser = application_for_pid(host_pid, timeout=10)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for node, _ in elements(chooser):
            name = node.get_name() or ""
            if node.get_role() == Atspi.Role.PUSH_BUTTON and "Calculator" in name and str(calc_pid) in name:
                activate_button_element(node)
                return
        time.sleep(0.05)
    raise RuntimeError("The real window picker did not offer the Calculator we launched")


class CalculatorScript:
    """Use the approved tools only and expose action acknowledgements to the test driver."""
    def __init__(self):
        self.typing = threading.Event()
        self.ready = threading.Event()
        self.accepted = []
        self.error = None

    def reply(self, body):
        try:
            outputs = [item for item in body["input"] if item.get("type") == "function_call_output"]
            step = len(outputs)
            if step == 0:
                native = {t.get("name", t.get("type")) for t in body["tools"]}
                expected = {"window_observe", "window_press", "window_set_text"}
                if not expected <= native <= expected | {"request_user_input"}:
                    raise RuntimeError(f"Unexpected tools for a one-window accessibility grant: {native}")
                self.ready.set()
                if not self.typing.wait(timeout=12):
                    raise RuntimeError("The foreground typing did not start")
            after_action = step > 0 and step <= 2 * len(EXPRESSION) and step % 2 == 0
            if after_action:
                if tool_output(body, step - 1) != {"accepted": True}:
                    raise RuntimeError("Calculator rejected an observed button")
                self.accepted.append(time.monotonic())
            if step == 0 or after_action:
                return call_item(step, "window_observe", {})
            rows = tool_output(body, step - 1)
            if any("Foreground typing" in str(row) for row in rows):
                raise RuntimeError("Codex received the other app's tree")
            index = step // 2
            if index >= len(EXPRESSION):
                if any(row.get("text") == "12" or row.get("name") == "12" for row in rows):
                    return message_item("Calculator shows 12")
                if index > len(EXPRESSION) + 4:
                    raise RuntimeError("Calculator never exposed the evaluated expression to Codex")
                time.sleep(.15)
                return call_item(step, "window_observe", {})
            handle, = [row["button"] for row in rows if row.get("name") == EXPRESSION[index] and "button" in row]
            return call_item(step, "window_press", {"button": handle})
        except Exception as error:
            self.error = error
            raise


def open_host(stack, pid, home):
    entry = os.environ.get("DESKTOP_CONTROL_TEST_WINDOW_COMMAND")
    command = ([entry, "--pid", str(pid)] if entry else
               [sys.executable, "-m", "desktop_control", "codex-window", str(pid), "--accessibility", "vercel"])
    return launch(stack, [*command, "--prompt", "Calculate in the approved window."],
                  env={**os.environ, "CODEX_HOME": str(home)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  text=True)


def verify_stop(calculator, calc_app):
    held = threading.Event()
    release = threading.Event()

    def delayed_click(body):
        count = sum(item.get("type") == "function_call_output" for item in body["input"])
        if count == 0:
            return call_item(0, "window_observe", {})
        if count != 1:
            raise RuntimeError("A tool completed after user revocation")
        nine, = [row["button"] for row in tool_output(body, 0) if row.get("name") == "9" and "button" in row]
        held.set()
        if not release.wait(15):
            raise RuntimeError("Timed out waiting for the Stop acknowledgement")
        return call_item(1, "window_press", {"button": nine})

    with ExitStack() as stack:
        home = stack.enter_context(scripted_home(delayed_click))
        host = open_host(stack, calculator.pid, home)
        stack.callback(release.set)
        approve_calculator(host.pid, calculator.pid)
        if not held.wait(10):
            raise RuntimeError("The idle-turn test did not obtain a real Calculator button")
        entry = os.environ.get("DESKTOP_CONTROL_TEST_WINDOW_COMMAND")
        stop_cmd = [entry, "stop"] if entry else [sys.executable, "-m", "desktop_control", "stop-window"]
        stop = subprocess.run(stop_cmd,
                              capture_output=True, text=True, timeout=15, check=True)
        if not json.loads(stop.stdout).get("stopped"):
            raise RuntimeError("The host did not acknowledge the Stop request")
        release.set()
        _, err = host.communicate(timeout=10)
        if not host.returncode or "Window access ended" not in err or "12" not in displayed_texts(calc_app):
            raise RuntimeError(f"A revoked model turn stayed active or affected Calculator: {err}")
        print("PASS: Stop acknowledged during a live Codex turn with an observed button; "
              "the turn ended and Calculator still showed 12", flush=True)


def run(directory, compositor_pid):
    if private_lab(directory, compositor_pid) != "org.freedesktop.impl.portal.desktop.gnome":
        raise RuntimeError("This test needs the isolated GNOME compositor")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    with ExitStack() as stack:
        calculator = launch(stack, ["gnome-calculator", "--mode", "basic"])
        calc_app = application_for_pid(calculator.pid, timeout=10)
        field = directory / "foreground-text.txt"
        peer = launch(stack, [sys.executable, __file__, "--typing-app", str(field)])
        application_for_pid(peer.pid, timeout=8)

        script = CalculatorScript()
        home = stack.enter_context(scripted_home(script.reply))
        host = open_host(stack, calculator.pid, home)
        stack.callback(script.typing.set)
        approve_calculator(host.pid, calculator.pid)
        if not script.ready.wait(10):
            raise RuntimeError(f"Codex never called the model: {host.stderr.read() if host.poll() is not None else script.error}")

        # On this disposable desktop the test user owns a separate Mutter keyboard connection.
        # Its fd and D-Bus session never go to the Codex host.
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        focus_private_gnome_window(peer.pid)
        def press(symbol):
            for down in (True, False):
                call(bus, REMOTE, session, interface, "NotifyKeyboardKeysym", "(ub)", symbol, down)

        # Shell's focus transition can outlive activateWindow(). Confirm actual
        # entry delivery and remove the calibration character before measuring.
        deadline = time.monotonic() + 4
        while not field.exists() or not field.read_text():
            if time.monotonic() >= deadline:
                raise RuntimeError("The peer did not receive keyboard focus")
            press(ord("z"))
            time.sleep(.12)
        for _ in range(len(field.read_text())):
            press(0xff08)  # BackSpace
        while field.read_text():
            if time.monotonic() >= deadline:
                raise RuntimeError("The peer did not acknowledge keyboard calibration")
            time.sleep(.02)
        sentence = "i keep typing in another app "
        sent = ""
        start = time.monotonic()
        while len(sent) < len(sentence) or len(script.accepted) < len(EXPRESSION):
            if time.monotonic() - start > 30 or host.poll() is not None or script.error:
                raise RuntimeError(f"Turn ended before the overlap check: {script.error}, {script.accepted}")
            ch = sentence[len(sent) % len(sentence)]
            press(ord(ch))
            sent += ch
            if field.exists() and field.read_text():
                script.typing.set()
            time.sleep(0.055)
        end = time.monotonic()
        out, err = host.communicate(timeout=20)
        if host.returncode or json.loads(out)["response"] != "Calculator shows 12":
            raise RuntimeError(f"Codex failed to verify the result: {err}, {script.error}")
        if field.read_text() != sent or not all(start < t < end for t in script.accepted):
            raise RuntimeError(f"The foreground editor missed input or the actions did not overlap: {sent!r}, {field.read_text()!r}")
        if "12" not in displayed_texts(calc_app):
            raise RuntimeError("The independent Calculator display reading disagrees with the model")
        print(f"PASS: selected stock Calculator in the real window picker, Codex pressed 7 + 5 = through Vercel, "
              f"read 12, and GNOME delivered all {len(sent)} concurrent characters to the foreground editor", flush=True)
        verify_stop(calculator, calc_app)


if __name__ == "__main__":
    if sys.argv[1] == "--typing-app":
        sys.exit(typing_app(Path(sys.argv[2])))
    run(Path(sys.argv[1]), int(sys.argv[2]))
