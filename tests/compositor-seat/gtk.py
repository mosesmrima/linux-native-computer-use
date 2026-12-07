"""A normal Wayland app. The compositor test observes edits through a separate file."""
import os
import sys
from pathlib import Path
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

app = Gtk.Application()
def open_window(app):
    window = Gtk.ApplicationWindow(application=app, title=sys.argv[1], default_width=460, default_height=400)
    if len(sys.argv) > 3:
        def record_focus(window, _property):
            with Path(sys.argv[3]).open("a") as log:
                print(int(window.is_active()), file=log)
        window.connect("notify::is-active", record_focus)
        style = Gtk.CssProvider()
        style.load_from_string("textview { font-size: 20px; } textview text { background: #fbf2ff; color: #331f3f; }")
        Gtk.StyleContext.add_provider_for_display(window.get_display(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    text = Gtk.TextView(left_margin=20, top_margin=20)
    if len(sys.argv) > 3:
        text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    buf = text.get_buffer()
    buf.connect("changed", lambda b: Path(sys.argv[2]).write_text(b.get_text(*b.get_bounds(), False)))
    if len(sys.argv) > 3 and os.environ.get("COMPOSITOR_ELECTRON_MODE") == "takeover":
        def publish_test_selections(_controller, key, _code, _state):
            if key != Gdk.KEY_F9:
                return False
            for kind, clipboard in [("clipboard", text.get_clipboard()), ("primary", text.get_primary_clipboard())]:
                data = GLib.Bytes.new(f"private peer {kind}".encode())
                content = Gdk.ContentProvider.new_union([
                    Gdk.ContentProvider.new_for_bytes("text/plain;charset=utf-8", data),
                    Gdk.ContentProvider.new_for_bytes("text/plain", data),
                    Gdk.ContentProvider.new_for_bytes(f"application/x-window-trial-{kind}", data),
                ])
                if not clipboard.set_content(content):
                    raise RuntimeError(f"The private {kind} could not be seeded")
            Path(sys.argv[2]).with_name("selections-ready").touch()
            return True

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", publish_test_selections)
        text.add_controller(keys)
    window.set_child(text)
    window.present()
    text.grab_focus()
app.connect("activate", open_window)
app.run([])
