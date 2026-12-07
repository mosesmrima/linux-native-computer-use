"""Run the public Codex CLI with independent semantic-window and foreground-monitor grants."""

import base64
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from desktop_control.semantics import AccessibleRef, Atspi, SemanticWindow, application_for_pid
from gnome_portal_restore_smoke import enable_keyboard, wait_for_dialog
from kde_portal_remote_smoke import approve as approve_kde
from portal_capture_scope_smoke import activate_named, private_lab, scan
from semantic_window_smoke import button, find_window, labels


def shows_foreground(body, capture_index):
    output = next(item["output"] for item in body["input"] if item.get("type") == "function_call_output"
                  and item["call_id"] == f"call_desktop_{capture_index}")
    image, = output
    prefix = "data:image/jpeg;base64,"
    if image["type"] != "input_image" or not image["image_url"].startswith(prefix):
        raise RuntimeError("Codex did not forward the shared monitor JPEG as model image input")
    loader = GdkPixbuf.PixbufLoader.new_with_type("jpeg")
    loader.write(base64.b64decode(image["image_url"][len(prefix):], validate=True))
    loader.close()
    pixbuf = loader.get_pixbuf()
    if (pixbuf.get_width(), pixbuf.get_height()) != (1024, 768):
        raise RuntimeError("Unexpected virtual monitor dimensions")
    pixels = pixbuf.get_pixels()
    def matches(x, y, pattern):
        off = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
        return all((v >= 145 if bit else v <= 70) for v, bit in zip(pixels[off:off + 3], pattern))
    if matches(740, 540, (0, 0, 1)):
        return "confirmed"
    if matches(255, 265, (0, 1, 0)) and matches(740, 540, (1, 0, 1)):
        return "ready"
    return "waiting"


class Script:
    def __init__(self, events):
        self.events = events
        self.before_press = None
        self.calls = []
        self.handle = None

    def __call__(self, body):
        previous = self.calls[-1] if self.calls else None
        last = len(self.calls) - 1
        args = {}
        if previous is None:
            names = {tool.get("name") for tool in body["tools"]}
            if not {"monitor_capture", "monitor_key", "monitor_click", "window_observe", "window_press"} <= names:
                raise RuntimeError("The approved monitor and scoped window tools were not advertised together")
            name = "window_observe"
        elif previous == "window_observe":
            tree = tool_output(body, last)
            if "window_press" in self.calls:
                if "left applied" in labels(tree):
                    events = [json.loads(line) for line in self.events.read_text().splitlines()]
                    if not self.before_press or not self.before_press[-1]["active"] or any(
                        not event["active"] for event in events[len(self.before_press):]
                    ):
                        raise RuntimeError(f"Foreground lost focus during the background action: {events}")
                    return message_item("Background button and foreground monitor actions completed.")
                if self.calls.count("window_observe") >= 7:
                    raise RuntimeError(f"Background status did not update: {labels(tree)}")
                name = "window_observe"
            else:
                if "left pending" not in labels(tree) or "right pending" in labels(tree):
                    raise RuntimeError("Codex saw the wrong accessible window")
                self.handle = button(tree, "Apply")
                name = "monitor_capture"
        elif previous == "monitor_capture":
            visual = shows_foreground(body, last)
            if visual == "confirmed" and "monitor_click" in self.calls:
                name, args = "monitor_key", {"key": "F9"}
            elif visual == "ready" and self.calls.count("monitor_click") < 4:
                name, args = "monitor_click", {"x": 260, "y": 270}
            elif self.calls.count("monitor_capture") < 8:
                time.sleep(0.15)
                name = "monitor_capture"
            else:
                raise RuntimeError("The monitor did not show the two foreground reference marks")
        elif previous == "monitor_click":
            time.sleep(0.15)
            name = "monitor_capture"
        elif previous == "monitor_key":
            self.before_press = [json.loads(line) for line in self.events.read_text().splitlines()]
            name, args = "window_press", {"button": self.handle}
        else:
            name = "window_observe"
        self.calls.append(name)
        return call_item(last + 1, name, args)


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    events = directory / "codex-foreground-events"
    with ExitStack() as resources:
        target = resources.enter_context(subprocess.Popen([sys.executable, "tests/gtk_semantic_fixture.py"],
                                        stdout=subprocess.PIPE, text=True))
        resources.callback(target.terminate)
        if target.stdout.readline().strip() != "semantic-fixture-ready":
            raise RuntimeError("The background fixture did not start")
        app = application_for_pid(target.pid)
        ref = AccessibleRef.from_node(find_window(app, "left"))
        peer = SemanticWindow(app, AccessibleRef.from_node(find_window(app, "right")))
        fg = resources.enter_context(subprocess.Popen([sys.executable, "tests/gtk_pointer_fixture.py", str(events)],
                                    env={**os.environ, "DESKTOP_CONTROL_CLICK_FEEDBACK": "1"}))
        resources.callback(fg.terminate)
        script = Script(events)
        home = resources.enter_context(scripted_home(script))
        cmd = [sys.executable, "-m", "desktop_control", "codex-window", str(target.pid),
               "--codex", os.environ["DESKTOP_CONTROL_TEST_CODEX"], "--prompt", "Operate the two approved targets",
               "--monitor", "ask"]
        proc = resources.enter_context(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       env={**os.environ, "CODEX_HOME": str(home)}, text=True))
        resources.callback(proc.terminate)
        picker = application_for_pid(proc.pid, timeout=8)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            selected = [node for node in scan(picker) if ref.path in node.get_name() and
                        node.get_role() == Atspi.Role.PUSH_BUTTON]
            if len(selected) == 1:
                activate_named(selected, selected[0].get_name())
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"Picker did not expose the exact duplicate-title window: {[n.get_name() for n in scan(picker)]}")
        if backend.endswith(".gnome"):
            dialog = wait_for_dialog()
            enable_keyboard(dialog)
            activate_named(scan(dialog), "Share")
        else:
            approve_kde(backend)
        out, err = proc.communicate(timeout=35)
        if proc.returncode or json.loads(out)["response"] != "Background button and foreground monitor actions completed.":
            raise RuntimeError(f"Codex window/monitor turn failed: {script.calls}, {out}, {err}")
        log = [json.loads(line) for line in events.read_text().splitlines()]
        if not any(e["kind"] == "press" and e["x"] == 260 and e["y"] == 270 for e in log):
            raise RuntimeError("The foreground fixture did not receive the image-targeted click")
        if not any(e["kind"] == "key-down" and e["x"] == 0xffc6 and e["active"] for e in log):
            raise RuntimeError("The foreground fixture did not receive F9 with focus")
        if "right pending" not in labels(peer.observe()):
            raise RuntimeError("The background semantic action affected the sibling")
        print("PASS: codex-window forwarded the shared-monitor JPEG, clicked its colored mark, sent F9 to its "
              "foreground app and activated the independently selected background window", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
