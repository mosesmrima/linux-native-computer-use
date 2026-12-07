"""Independent GTK application with separately exported window and app actions."""
from pathlib import Path
import sys
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gdk, Gio, GLib, Gtk

lab, tag = Path(sys.argv[1]), sys.argv[2]
app = Gtk.Application(application_id=f'org.example.NativeWindow{tag}')

def action(group, name, callback, enabled=True, parameter=None):
    a = Gio.SimpleAction.new(name, GLib.VariantType.new(parameter) if parameter else None)
    a.set_enabled(enabled)
    a.connect('activate', callback)
    group.add_action(a)

def open_windows(app):
    action(app, 'global', lambda *_: (lab / f'global-{tag}').touch())
    for title in ([f'Approved {tag}', 'Sibling A'] if tag == 'A' else [f'Approved {tag}']):
        win = Gtk.ApplicationWindow(application=app, title=title, default_width=320, default_height=370)
        win.set_decorated(False)
        action(win, 'mark', lambda *_, title=title: (lab / f'marked-{title}').touch())
        action(win, 'off', lambda *_: None, enabled=False)
        action(win, 'argument', lambda *_: None, parameter='s')
        content = Gtk.Label(label='\n'.join(f'{title} row {i} · '+('abcdefghij '*10) for i in range(150)))
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(content)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        button = Gtk.Button(label=f'Mark {title}')
        button.connect('clicked',lambda *_, title=title: (lab / f'clicked-{title}').touch())
        editable = Gtk.Entry()
        editable.connect('changed',lambda entry,title=title: (lab/f'text-{title}').write_text(entry.get_text()))
        editable.connect('activate',lambda _,title=title: (lab/f'entered-{title}').touch())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        def record(_, keyval, keycode, modifiers, title=title):
            name = Gdk.keyval_name(keyval)
            if name not in ('Control_L','Shift_L'):
                prefix = 'Ctrl+' if modifiers & Gdk.ModifierType.CONTROL_MASK else ('Shift+' if modifiers & Gdk.ModifierType.SHIFT_MASK else '')
                with (lab/f'keys-{title}').open('a') as log: print(prefix+name,file=log)
            return False
        keys.connect('key-pressed',record)
        win.add_controller(keys)
        box.append(editable)
        box.append(button)
        slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        slider.set_value(50)
        slider.set_size_request(-1,40)
        slider.connect('value-changed',lambda s,title=title: (lab/f'dragged-{title}').write_text(str(s.get_value())))
        def slider_size(widget, clock, title=title, win=win):
            valid, bounds = widget.compute_bounds(win)
            if valid and bounds.get_width() > 60:
                x, y = bounds.get_x(), bounds.get_y()+bounds.get_height()/2
                width = bounds.get_width()
                (lab/f'slider-{title}').write_text(f'{int(width)} {int(x+width/2)} {int(y)} {int(x+width*.85)}')
                return False
            return True
        slider.add_tick_callback(slider_size)
        box.append(slider)
        scroll.set_vexpand(True)
        box.append(scroll)
        win.set_child(box)
        for axis, adj in [('x',scroll.get_hadjustment()), ('y',scroll.get_vadjustment())]:
            adj.connect('value-changed',lambda a,axis=axis,title=title: (lab / f'scrolled-{title}-{axis}').write_text(str(a.get_value())))
        win.present()
    (lab / f'ready-{tag}').touch()

app.connect('activate', open_windows)
app.run([])
