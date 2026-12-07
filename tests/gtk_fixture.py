#!/usr/bin/env python3
"""Small Wayland test application with observable, harmless actions."""

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

app = Gtk.Application(application_id="org.example.DesktopControlFixture")


def activate(_app):
    window = Gtk.ApplicationWindow(application=app, title="Desktop Control Test Fixture")
    window.set_default_size(420, 260)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    for edge in ("top", "bottom", "start", "end"):
        getattr(body, f"set_margin_{edge}")(24)

    semantic = Gtk.Button(label="Semantic test")
    semantic_status = Gtk.Label(label="Semantic action pending")
    semantic.connect("clicked", lambda _button: semantic_status.set_label("Semantic action observed"))
    codex_action = Gtk.Button(label="Codex test")
    codex_status = Gtk.Label(label="Codex action pending")
    codex_action.connect("clicked", lambda _button: codex_status.set_label("Codex action observed"))
    input_status = Gtk.Label(label="Key event pending")
    focus = Gtk.Label(label="Fixture inactive")
    window.connect("notify::is-active", lambda widget, _property: focus.set_label(
        "Fixture active" if widget.is_active() else "Fixture inactive"
    ))
    keyboard = Gtk.EventControllerKey.new()

    def on_key(_controller, keyval, _keycode, _state):
        if keyval in (Gdk.KEY_F8, Gdk.KEY_F9):
            key = Gdk.keyval_name(keyval)
            event_log = os.environ.get("DESKTOP_CONTROL_KEY_LOG")
            if event_log:
                received = GLib.get_monotonic_time()
                with open(event_log, "a", encoding="ascii") as log:
                    log.write(f"{received} {key}\n")
            input_status.set_label(f"{key} key event observed")
            return True
        return False

    def log_release(_controller, keyval, _keycode, _state):
        with open(os.environ["DESKTOP_CONTROL_RELEASE_LOG"], "a", encoding="ascii") as log:
            print(GLib.get_monotonic_time(), Gdk.keyval_name(keyval), file=log)

    if os.environ.get("DESKTOP_CONTROL_RELEASE_LOG"):
        keyboard.connect("key-released", log_release)
    keyboard.connect("key-pressed", on_key)
    window.add_controller(keyboard)
    for widget in (semantic, semantic_status, codex_action, codex_status, input_status, focus):
        body.append(widget)
    window.set_child(body)
    if os.environ.get("DESKTOP_CONTROL_FULLSCREEN_FIXTURE") == "1":
        window.fullscreen()
    window.present()
    GLib.idle_add(lambda: print("fixture-ready", flush=True))


app.connect("activate", activate)
raise SystemExit(app.run())
