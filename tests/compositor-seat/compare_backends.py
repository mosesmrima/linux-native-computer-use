"""Measure button activation and field editing through two public desktop APIs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

TEXT = "venue confirmed for friday"
WARMUPS = 2
SAMPLES = 10


def require_lab(directory):
    directory = directory.resolve(strict=True)
    if (Path(os.environ["XDG_RUNTIME_DIR"]).resolve() != directory / "runtime"
            or os.environ["WAYLAND_DISPLAY"] not in {"wayland-desktop-control", "wayland-kde-lab"}):
        raise RuntimeError("Run this test in the dedicated private desktop")


def show_app(directory):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    app = Gtk.Application(application_id="org.example.WindowComparison")

    def open_window(application):
        window = Gtk.ApplicationWindow(application=application, title="Venue",
                                       default_width=480, default_height=550)
        css = Gtk.CssProvider()
        css.load_from_string(".comparison-button { background: #225d7e; color: white; }")
        Gtk.StyleContext.add_provider_for_display(window.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True, spacing=4)
        button = Gtk.Button(label="Confirm 0")
        button.add_css_class("comparison-button")
        count = 0

        def clicked(_button):
            nonlocal count
            count += 1
            button.set_label(f"Confirm {count}")
            (directory / "count").write_text(str(count))

        button.connect("clicked", clicked)
        field = Gtk.Entry(placeholder_text="Venue confirmation")
        field.update_property([Gtk.AccessibleProperty.LABEL], ["Venue confirmation"])
        field.connect("changed", lambda widget: (directory / "target-text").write_text(widget.get_text()))
        column.append(button)
        column.append(field)
        window.set_child(column)
        window.present()
        (directory / "comparison-pid").write_text(str(os.getpid()))

    app.connect("activate", open_window)
    app.run([])


def wait_for(check, description, timeout=10):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= end:
            raise TimeoutError(description)
        time.sleep(.003)


def elapsed(start):
    return round((time.monotonic_ns() - start) / 1_000_000, 3)


class SemanticCli:
    def __init__(self, directory):
        self.directory = directory
        self.executable = os.environ["DESKTOP_CONTROL_AGENT_DESKTOP"]
        self.version = subprocess.check_output([self.executable, "--version"], text=True).strip()
        if self.version != "agent-desktop 1.4.0":
            raise RuntimeError(f"Unexpected benchmark CLI: {self.version}")
        self.env = {**os.environ, "AGENT_DESKTOP_HOME": str(directory / "vercel")}
        self.window = None

    def command(self, *args, check=True):
        result = subprocess.run([self.executable, *args], capture_output=True, text=True,
                                timeout=12, env=self.env)
        reply = json.loads(result.stdout)
        if check and (result.returncode or not reply.get("ok")):
            raise RuntimeError(f"{args[0]}: {reply.get('error')}")
        return reply

    def select(self):
        pid = int((self.directory / "comparison-pid").read_text())
        def find():
            windows = self.command("list-windows")["data"]
            matches = [w["id"] for w in windows if w.get("pid") == pid and w.get("title") == "Venue"]
            if len(matches) != 1:
                return False
            self.window, = matches
            return True
        wait_for(find, "Semantic CLI could not discover unique test window")

    def observe(self):
        return self.command("snapshot", "--window-id", self.window, "--max-depth", "20")["data"]["tree"]

    def action(self, observation, label, typing=False):
        nodes = [observation]
        matches = []
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("children", []))
            if node.get("name") == label and "ref_id" in node:
                matches.append(node["ref_id"])
        if len(matches) != 1:
            raise RuntimeError(f"No unique semantic reference for {label}")
        if typing:
            self.command("set-value", matches[0], TEXT)
        else:
            self.command("click", matches[0])

    def screenshot(self):
        try:
            result = self.command("screenshot", "--window-id", self.window,
                                  str(self.directory / "semantic-capture.png"), check=False)
        except subprocess.TimeoutExpired:
            return "timed out after 12 seconds"
        return "captured" if result["ok"] else result["error"]["code"]

    def close(self):
        pass


class PixelHost:
    version = "codex-window compositor dispatch"

    def __init__(self, directory):
        from desktop_control.compositor_trial import WindowGrant
        self.grant = WindowGrant()
        self.directory = directory
        self.retries = 0

    def select(self):
        self.grant.request()

    def observe(self):
        result = self.grant.dispatch("window_capture", {})
        return json.loads(result[0]["text"])

    def action(self, image, label, typing=False):
        from desktop_control.codex import ToolError
        for attempt in range(4):
            point = {"frame": image["frame"], "x": image["width"] // 2,
                     "y": image["height"] * (3 if typing else 1) // 4}
            try:
                self.grant.dispatch("window_click", point)
                break
            except ToolError:
                if attempt == 3:
                    raise
                self.retries += 1
                image = self.observe()
        if typing:
            self.grant.dispatch("window_type", {"text": TEXT})

    def screenshot(self):
        result, = self.grant.call("Capture")
        (self.directory / "routed-capture.png").write_bytes(result["png"])
        return "captured"

    def close(self):
        try:
            self.grant.stop()
        finally:
            self.grant.bus.close_sync(None)


def check_pixels(path):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    frame = GdkPixbuf.Pixbuf.new_from_file(str(path))
    raw = frame.get_pixels()
    alpha = b"\xff" if frame.get_has_alpha() else b""
    return {"width": frame.get_width(), "height": frame.get_height(),
            "has_target_colour": (bytes.fromhex("225d7e") + alpha) * 10 in raw,
            "has_peer_colour": (bytes.fromhex("fbf2ff") + alpha) * 10 in raw}


def measure(directory, arm):
    backend = {"vercel": SemanticCli, "routed": PixelHost}[arm](directory)
    rows = []
    count_file = directory / "count"
    try:
        backend.select()
        wait_for(lambda: (directory / "go").exists(), "Missing independent foreground typing", timeout=40)
        for i in range(WARMUPS + SAMPLES):
            start = time.monotonic_ns()
            observation = backend.observe()
            observed = elapsed(start)
            action_start = time.monotonic_ns()
            backend.action(observation, f"Confirm {i}")
            expected = str(i + 1)
            wait_for(lambda: count_file.exists() and count_file.read_text() == expected, "GTK received no click")
            if i >= WARMUPS:
                rows.append({"observe_ms": observed, "action_to_application_ms": elapsed(action_start),
                             "observe_and_act_ms": elapsed(start)})
            # Space clicks beyond GTK's double-click threshold. Outside timed region.
            time.sleep(.55)
        observation = backend.observe()
        start = time.monotonic_ns()
        backend.action(observation, "Venue confirmation", typing=True)
        text = directory / "target-text"
        wait_for(lambda: text.exists() and text.read_text() == TEXT, "GTK field value mismatch")
        edit_ms = elapsed(start)
        screenshot = backend.screenshot()
        capture = {"status": screenshot}
        if screenshot == "captured":
            name = "semantic-capture.png" if arm == "vercel" else "routed-capture.png"
            capture.update(check_pixels(directory / name))
        if arm == "routed" and (not capture["has_target_colour"] or capture["has_peer_colour"]):
            raise RuntimeError(f"Selected-window pixel check failed: {capture}")
        result = {"desktop": os.environ["XDG_CURRENT_DESKTOP"], "arm": arm, "version": backend.version,
                  "count": int(count_file.read_text()), "text": text.read_text(), "capture": capture,
                  "warmups": WARMUPS, "samples": rows, "field_edit_ms": edit_ms,
                  "additional_capture_retries": getattr(backend, "retries", None)}
        (directory / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")
    finally:
        backend.close()


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    lab = Path(path)
    require_lab(lab)
    if operation == "app":
        show_app(lab)
    elif operation == "measure":
        measure(lab, os.environ["COMPOSITOR_COMPARISON"])
    else:
        raise SystemExit("Expected app or measure")
