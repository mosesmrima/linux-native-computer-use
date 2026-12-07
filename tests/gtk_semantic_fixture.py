#!/usr/bin/env python3
"""Expose independent actions in top-level windows that share a title."""

import os

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

TITLE = "Duplicate Wayland window"


def open_window(app, slot):
    window = Gtk.ApplicationWindow(application=app, title=TITLE)
    window.set_default_size(340, 230)
    gtk_path = f"{app.get_dbus_object_path()}/window/{window.get_id()}"
    window.update_property([Gtk.AccessibleProperty.DESCRIPTION], [gtk_path])

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    canvas = Gtk.Box(vexpand=True, hexpand=True)
    canvas.add_css_class(f"test-{slot}")
    status = Gtk.Label(label=f"{slot} pending")
    focus = Gtk.Label(label=f"{slot} unfocused")
    window.connect("notify::is-active", lambda widget, _property: focus.set_label(
        f"{slot} {'focused' if widget.is_active() else 'unfocused'}"
    ))
    apply = Gtk.Button(label="Apply")
    apply.connect("clicked", lambda _button: status.set_label(f"{slot} applied"))
    close = Gtk.Button(label="Close this window")
    close.connect("clicked", lambda _button: window.close())
    for widget in (canvas, status, focus):
        box.append(widget)
    if os.environ.get("DESKTOP_CONTROL_EDITABLE_FIXTURE") == "1":
        field = Gtk.Entry()
        field.set_text(f"{slot} initial")
        box.append(field)
    reopen = Gtk.Button(label="Open replacement")
    reopen.connect("clicked", lambda _button: open_window(app, "replacement"))
    controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    for widget in (apply, close, reopen):
        controls.append(widget)
    box.append(controls)
    window.set_child(box)
    window.present()


def start(app):
    colors = Gtk.CssProvider()
    colors.load_from_data(
        b".test-left {background-color:#00ff00;} .test-right {background-color:#ff00ff;}"
        b".test-replacement {background-color:#0000ff;}"
    )
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), colors, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    open_window(app, "left")
    open_window(app, "right")
    print("semantic-fixture-ready", flush=True)


if __name__ == "__main__":
    application = Gtk.Application(application_id="org.example.NativeSemanticWindow")
    application.connect("activate", start)
    raise SystemExit(application.run())
