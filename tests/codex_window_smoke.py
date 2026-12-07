"""Two installed Codex engines operate two scoped windows in one Wayland application."""

import json
import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from desktop_control.semantics import AccessibleRef, SemanticWindow, application_for_pid
from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from portal_capture_scope_smoke import private_lab
from semantic_window_smoke import button, find_window, labels


def focus_reader(app, scopes, backend):
    if backend.endswith(".gnome"):
        from gi.repository import Gio
        from gnome_compositor_smoke import call
        from semantic_window_smoke import BINDING, BINDING_PATH, SHELL
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        owner, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                      "GetNameOwner", "(s)", "org.example.NativeSemanticWindow")
        paths = {slot: find_window(app, slot).get_description() for slot in scopes}
        # Independent test-user setup and a compositor-side focus measurement.
        call(bus, SHELL, BINDING_PATH, BINDING, "FocusGtkWindow", "(so)", owner, paths["right"])

        def focused():
            return {slot for slot, path in paths.items() if
                    call(bus, SHELL, BINDING_PATH, BINDING, "LookupGtkWindow", "(so)", owner, path)[2]}
        return focused

    def focused():
        return {slot for slot, scope in scopes.items() if f"{slot} focused" in labels(scope.observe())}
    return focused


class Script:
    def __init__(self, slot, proceed):
        self.slot = slot
        self.proceed = proceed
        self.observed = threading.Event()
        self.calls = []
        self.protected_edit = False
        self.error = None

    def __call__(self, body):
        try:
            return self.step(body)
        except Exception as error:
            self.error = error
            raise

    def step(self, body):
        index = len(self.calls)
        prev = self.calls[-1] if self.calls else None
        desired = f"{self.slot} — café 東京"
        args = {}
        if not prev:
            native = {t["name"] for t in body["tools"] if t.get("name", "").startswith(("window_", "monitor_"))}
            if native != {"window_observe", "window_press", "window_set_text"}:
                raise RuntimeError(f"Unexpected native tools in semantic-only mode: {native}")
            tool = "window_observe"
        elif prev == "window_observe":
            tree = tool_output(body, index - 1)
            peer = "right" if self.slot == "left" else "left"
            if f"{peer} pending" in labels(tree):
                raise RuntimeError("The model observed a sibling of the selected window")
            fields = [n for n in tree if "editable" in n]
            if len(fields) != 1:
                raise RuntimeError(f"Expected one editable control, got {tree}")
            field, = fields
            if index == 1:
                if f"{self.slot} pending" not in labels(tree) or field["text"] != f"{self.slot} initial":
                    raise RuntimeError(f"Unexpected {self.slot} tree: {labels(tree)}, field {field}")
                self.observed.set()
                if not self.proceed.wait(timeout=15):
                    raise RuntimeError("Concurrent window observation did not finish")
            if field["text"] != desired:
                if self.protected_edit and field["text"] != "Independent edit":
                    raise RuntimeError("The external edit was overwritten")
                tool, args = "window_set_text", {"editable": field["editable"], "text": desired}
            elif "window_press" not in self.calls:
                tool, args = "window_press", {"button": button(tree, "Apply")}
            elif f"{self.slot} applied" in labels(tree):
                return message_item(f"{self.slot} applied")
            else:
                tool = "window_observe"
        else:
            if prev == "window_set_text" and self.slot == "left" and not self.protected_edit:
                output = next(item["output"] for item in body["input"] if item.get("type") == "function_call_output"
                              and item["call_id"] == f"call_desktop_{index - 1}")
                if "Field changed since observation" not in str(output):
                    raise RuntimeError(f"Stale edit was not rejected: {output}")
                self.protected_edit = True
            elif tool_output(body, index - 1) != {"accepted": True}:
                raise RuntimeError("The application did not accept the current edit or button")
            tool = "window_observe"
        if index > 12:
            raise RuntimeError("Application did not reach the expected state")
        self.calls.append(tool)
        return call_item(index, tool, args)


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    proceed = threading.Event()
    with ExitStack() as resources:
        fixture = resources.enter_context(subprocess.Popen([sys.executable, "tests/gtk_semantic_fixture.py"],
                                         stdout=subprocess.PIPE, text=True,
                                         env={**os.environ, "DESKTOP_CONTROL_EDITABLE_FIXTURE": "1"}))
        resources.callback(fixture.terminate)
        if fixture.stdout.readline().strip() != "semantic-fixture-ready":
            raise RuntimeError("The GTK application did not start")
        app = application_for_pid(fixture.pid)
        scopes = {k: SemanticWindow(app, AccessibleRef.from_node(find_window(app, k))) for k in ("left", "right")}
        read_focus = focus_reader(app, scopes, backend)
        deadline = time.monotonic() + 4
        while len(initial := read_focus()) != 1:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"No unique focused window before the agents started: {initial}")
            time.sleep(0.05)
        agents = []
        for slot, scope in scopes.items():
            script = Script(slot, proceed)
            home = resources.enter_context(scripted_home(script))
            command = [sys.executable, "-m", "desktop_control", "codex-window", str(fixture.pid),
                       "--codex", os.environ["DESKTOP_CONTROL_TEST_CODEX"], "--prompt", f"Apply in {slot}",
                       "--window", scope.window.provider, scope.window.path]
            env = {**os.environ, "CODEX_HOME": str(home)}
            process = resources.enter_context(subprocess.Popen(command, env=env,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            resources.callback(process.terminate)
            agents.append((slot, script, command, env, process))
        resources.callback(proceed.set)
        try:
            for slot, script, _, _, process in agents:
                if not script.observed.wait(timeout=12):
                    detail = process.stderr.read() if process.poll() is not None else script.error
                    raise RuntimeError(f"Codex did not observe {slot}: {detail}")
            field, = [node for node in scopes["left"].observe() if "editable" in node]
            scopes["left"].replace_text(field["editable"], "Independent edit")
            _, _, command, env, _ = agents[0]
            competing = subprocess.run(command, env=env, capture_output=True, text=True, timeout=4)
            if competing.returncode == 0 or "Another native controller is using this exact window" not in competing.stderr:
                raise RuntimeError(f"Expected same-window ownership conflict: {competing.stderr}")
        finally:
            proceed.set()
        for slot, script, _, _, process in agents:
            out, err = process.communicate(timeout=10)
            if process.returncode or script.error or json.loads(out)["response"] != f"{slot} applied":
                raise RuntimeError(f"Codex failed to confirm {slot}: {script.error}, {out}, {err}")
        if read_focus() != initial:
            raise RuntimeError("The agents changed foreground focus")
        print("PASS: two codex-window CLI processes operated different same-title windows in one app, "
              "Unicode edits reached both fields, a stale edit and a third writer were refused, and focus was preserved", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
