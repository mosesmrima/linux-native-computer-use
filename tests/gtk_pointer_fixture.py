"""Fullscreen Wayland surface with reference marks and an application-side event log."""

import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

app = Gtk.Application(application_id="org.example.WaylandPointerFixture")


def activate(_app):
    win = Gtk.ApplicationWindow(application=app, title="Pointer fixture")
    canvas = Gtk.Fixed()
    win.set_child(canvas)
    canvas.set_focusable(True)
    canvas.grab_focus()
    style = Gtk.CssProvider()
    style.load_from_string(".marker {background: #00ff00;} .destination {background: #ff00ff;} .confirmed {background: #0000ff;}")
    Gtk.StyleContext.add_provider_for_display(win.get_display(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    for x, y, name in [(260, 270, "marker"), (740, 540, "destination")]:
        marker = Gtk.Box()
        marker.set_size_request(20, 20)
        marker.add_css_class(name)
        canvas.put(marker, x - 10, y - 10)

    feedback = os.environ.get("DESKTOP_CONTROL_CLICK_FEEDBACK") == "1"
    destination = marker

    def record(controller, kind, x, y, count=0):
        if feedback and kind == "press" and abs(x - 260) < 10 and abs(y - 270) < 10:
            destination.add_css_class("confirmed")
        state = controller.get_current_event_state()
        event = dict(time_ms=time.monotonic_ns() / 1_000_000, active=win.is_active(), kind=kind, x=x, y=y, count=count, shift=bool(state & Gdk.ModifierType.SHIFT_MASK),
                     held=bool(state & Gdk.ModifierType.BUTTON1_MASK))
        with open(sys.argv[1], "a") as log:
            print(json.dumps(event), file=log)

    def focus_changed(*_args):
        with open(sys.argv[1], "a") as log:
            print(json.dumps({"kind": "focus", "active": win.is_active()}), file=log)

    win.connect("notify::is-active", focus_changed)
    click = Gtk.GestureClick()
    click.set_button(0)
    click.connect("pressed", lambda c, n, x, y: record(c, "press", x, y, n))
    click.connect("released", lambda c, n, x, y: record(c, "release", x, y, n))
    motion = Gtk.EventControllerMotion()
    motion.connect("motion", lambda c, x, y: record(c, "motion", x, y))
    scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
    scroll.connect("scroll", lambda c, dx, dy: record(c, "scroll", dx, dy) or True)
    keyboard = Gtk.EventControllerKey()
    keyboard.connect("key-pressed", lambda c, key, code, state: record(c, "key-down", key, code) or False)
    keyboard.connect("key-released", lambda c, key, code, state: record(c, "key-up", key, code))
    for controller in (click, motion, scroll, keyboard):
        win.add_controller(controller)
    win.fullscreen()
    win.present()


app.connect("activate", activate)
raise SystemExit(app.run(sys.argv[:1]))
