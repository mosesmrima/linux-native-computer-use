#!/usr/bin/env python3
"""Provide two distinct, independently closable windows from one process."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

TARGET = "Wayland capture target"
PEER = "Wayland capture peer"


def create_window(app, title, dimensions, color):
    window = Gtk.ApplicationWindow(application=app, title=title)
    window.set_default_size(*dimensions)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    canvas = Gtk.Box(vexpand=True, hexpand=True)
    canvas.add_css_class(color)
    box.append(canvas)
    button = Gtk.Button(label=f"Close {title}")
    button.connect("clicked", lambda _button: window.close())
    box.append(button)
    window.set_child(box)
    window.present()


def start(app):
    colors = Gtk.CssProvider()
    colors.load_from_data(b".test-peer {background-color: #ff00ff;} .test-target {background-color: #00ff00;}")
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), colors, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    create_window(app, PEER, (480, 290), "test-peer")
    create_window(app, TARGET, (360, 240), "test-target")
    print("capture-fixture-ready", flush=True)


if __name__ == "__main__":
    application = Gtk.Application(application_id="org.example.DesktopCaptureFixture")
    application.connect("activate", start)
    raise SystemExit(application.run())
