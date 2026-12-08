"""An operator-facing GTK selector for exact AT-SPI roots."""

from collections import Counter

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango

from .semantics import AccessibleRef, Atspi, applications_for_pid, top_level_windows


def choose_window(pid=None, *, visual=False, timeout=None):
    if not Gtk.init_check():
        raise RuntimeError("A graphical session is required to choose a window")
    Atspi.set_timeout(1000, 2000)
    desktop = Atspi.get_desktop(0)
    if pid is not None:
        apps = applications_for_pid(pid)
    else:
        apps = []
        for index in range(desktop.get_child_count()):
            try:
                apps.append(desktop.get_child_at_index(index))
            except GLib.Error:
                continue  # The application exited while the chooser was opening.
    choices = []
    for app in apps:
        try:
            if app is None:
                continue
            owner, name = app.get_process_id(), app.get_name() or "Application"
            if visual:
                from .visual_window import bridge_path
                if not bridge_path(owner).is_socket() or app.get_toolkit_name() != "Qt":
                    continue
            for root in top_level_windows(app):
                if not root.get_state_set().contains(Atspi.StateType.DEFUNCT):
                    choices.append((name, root.get_name() or "Untitled window", owner, AccessibleRef.from_node(root)))
        except GLib.Error:
            continue  # The application may have exited while the chooser was opening.
    if not choices:
        if visual:
            raise LookupError("No supported Qt window found. Start a Qt Widgets app with codex-window launch APP first.")
        raise LookupError("No accessible application windows are available")
    if visual and pid is not None and len(choices) == 1:
        _, _, owner, ref = choices[0]
        return owner, ref  # The app will ask the operator to approve this exact window.

    window = Gtk.Window(title="Choose a window for Codex", default_width=520, default_height=440)
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for side in ("top", "bottom", "start", "end"):
        getattr(outer, f"set_margin_{side}")(16)
    window.set_child(outer)
    text = ("Choose the window to request. Its app will ask you to approve window images, clicks and text entry."
            if visual else "Choose a window to share its accessible controls and editable text with your configured Codex model.")
    outer.append(Gtk.Label(label=text, wrap=True, xalign=0))
    scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    outer.append(scroll)
    items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    scroll.set_child(items)
    result = []
    loop = GLib.MainLoop()

    def accept(_button, owner, ref):
        result.append((owner, ref))
        loop.quit()

    duplicates = Counter((owner, title) for _, title, owner, _ in choices)
    for name, title, owner, ref in sorted(choices, key=lambda row: (row[0].casefold(), row[1].casefold(), row[3].path)):
        detail = f"{name} · PID {owner}"
        if duplicates[owner, title] > 1:
            detail += f" · {ref.path}"
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.append(Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END))
        subtitle = Gtk.Label(label=detail, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        subtitle.add_css_class("dim-label")
        box.append(subtitle)
        button = Gtk.Button(child=box)
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"{title} — {detail}"])
        button.connect("clicked", accept, owner, ref)
        items.append(button)
    cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.END)
    cancel.connect("clicked", lambda _button: loop.quit())
    outer.append(cancel)
    window.connect("close-request", lambda _window: loop.quit() or True)
    window.present()
    expired = []

    def expire():
        expired.append(True)
        loop.quit()
        return GLib.SOURCE_REMOVE

    timer = GLib.timeout_add_seconds(max(1, int(timeout)), expire) if timeout else 0
    try:
        loop.run()
    finally:
        if timer and not expired:
            GLib.source_remove(timer)
        window.destroy()
    if expired and not result:
        raise RuntimeError("Window selection timed out")
    if not result:
        raise RuntimeError("Window selection cancelled")
    return result[0]
