#!/usr/bin/env python3
"""A GTK 4 window with one of each control the broader linux-window actions address.

Live target for tests/gnome_window_actions.py: checkboxes, a switch, a drop-down, a slider, a spin
button, an expander, tabs, a long scrolled list, a text field, a popover menu and a transient dialog.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

TITLE = "Linux window actions fixture"


def labelled_status(box, text):
    status = Gtk.Label(label=text)
    box.append(status)
    return status


def open_dialog(parent, status):
    dialog = Gtk.Window(title="Save changes?", transient_for=parent, modal=True)
    dialog.set_default_size(260, 120)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    content.append(Gtk.Label(label="Save the document before closing?"))
    name = Gtk.Entry()
    name.set_text("untitled.txt")
    content.append(name)
    save = Gtk.Button(label="Save")
    save.connect("clicked", lambda _b: (status.set_label(f"saved {name.get_text()}"), dialog.close()))
    cancel = Gtk.Button(label="Cancel")
    cancel.connect("clicked", lambda _b: (status.set_label("save cancelled"), dialog.close()))
    content.append(save)
    content.append(cancel)
    dialog.set_child(content)
    dialog.present()


def build(app):
    window = Gtk.ApplicationWindow(application=app, title=TITLE)
    window.set_default_size(420, 640)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    status = labelled_status(box, "status idle")

    check = Gtk.CheckButton(label="Enable feature")
    check.connect("toggled", lambda b: status.set_label(f"feature {'on' if b.get_active() else 'off'}"))
    box.append(check)

    switch_row = Gtk.Box(spacing=4)
    switch_row.append(Gtk.Label(label="Wi-Fi"))
    switch = Gtk.Switch()
    switch.update_property([Gtk.AccessibleProperty.LABEL], ["Wi-Fi"])
    switch.connect("notify::active", lambda s, _p: status.set_label(f"wifi {'on' if s.get_active() else 'off'}"))
    switch_row.append(switch)
    box.append(switch_row)

    drop = Gtk.DropDown.new_from_strings(["Red", "Green", "Blue"])
    drop.update_property([Gtk.AccessibleProperty.LABEL], ["Colour"])
    drop.connect("notify::selected", lambda d, _p: status.set_label(f"colour {d.get_selected()}"))
    box.append(drop)

    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
    scale.update_property([Gtk.AccessibleProperty.LABEL], ["Volume"])
    scale.connect("value-changed", lambda s: status.set_label(f"volume {int(s.get_value())}"))
    box.append(scale)

    spin = Gtk.SpinButton.new_with_range(0, 10, 1)
    spin.update_property([Gtk.AccessibleProperty.LABEL], ["Copies"])
    box.append(spin)

    entry = Gtk.Entry()
    entry.set_text("hello")
    entry.update_property([Gtk.AccessibleProperty.LABEL], ["Name"])
    box.append(entry)

    expander = Gtk.Expander(label="Advanced")
    expander.set_child(Gtk.Label(label="Hidden detail"))
    box.append(expander)

    notebook = Gtk.Notebook()
    for name in ("General", "Network"):
        notebook.append_page(Gtk.Label(label=f"{name} page"), Gtk.Label(label=name))
    box.append(notebook)

    rows = Gtk.ListBox()
    for index in range(60):
        rows.append(Gtk.Label(label=f"Row {index}"))
    scroller = Gtk.ScrolledWindow(vexpand=True)
    scroller.set_min_content_height(120)
    scroller.set_child(rows)
    box.append(scroller)

    menu = Gtk.MenuButton(label="Options")
    popover_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    about = Gtk.Button(label="About fixture")
    about.connect("clicked", lambda _b: status.set_label("about chosen"))
    popover_box.append(about)
    menu.set_popover(Gtk.Popover(child=popover_box))
    box.append(menu)

    save = Gtk.Button(label="Save as")
    save.connect("clicked", lambda _b: open_dialog(window, status))
    box.append(save)

    window.set_child(box)
    window.present()
    print("actions-fixture-ready", flush=True)


if __name__ == "__main__":
    application = Gtk.Application(application_id="org.example.LinuxWindowActions")
    application.connect("activate", build)
    raise SystemExit(application.run())
