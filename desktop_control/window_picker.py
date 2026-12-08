"""An operator-facing GTK selector for exact AT-SPI roots."""

from collections import Counter

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango

from .semantics import AccessibleRef, Atspi, applications_for_pid, top_level_windows


def _require_display():
    if not Gtk.init_check():
        raise RuntimeError("A graphical session is required to choose a window")
    Atspi.set_timeout(1000, 2000)


def _collect(pid=None, *, visual=False):
    """Every open, non-defunct top-level window as (application name, title, pid, ref)."""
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
    return choices


def list_windows(pid=None):
    """Open windows (optionally of one process) for matching against remembered apps; no UI."""
    from .remembered_select import Candidate

    _require_display()
    try:
        return [Candidate(owner, ref, name) for name, _title, owner, ref in _collect(pid)]
    except LookupError:
        return []  # The process has no accessible application.


def choose_window_remember(pid=None, timeout=None, remember_days=None):
    """The chooser with a "Remember this app" checkbox; returns a remembered_select.Choice."""
    from .remembered_select import Choice

    _require_display()
    choices = _collect(pid)
    if not choices:
        raise LookupError("No accessible application windows are available")
    owner, ref, name, remember = _present(choices, visual=False, timeout=timeout, remember_days=remember_days)
    return Choice(owner, ref, name, remember)


def choose_window(pid=None, *, visual=False, timeout=None):
    _require_display()
    choices = _collect(pid, visual=visual)
    if not choices:
        if visual:
            raise LookupError("No supported Qt window found. Start a Qt Widgets app with codex-window launch APP first.")
        raise LookupError("No accessible application windows are available")
    if visual and pid is not None and len(choices) == 1:
        _, _, owner, ref = choices[0]
        return owner, ref  # The app will ask the operator to approve this exact window.
    owner, ref, _name, _remember = _present(choices, visual=visual, timeout=timeout)
    return owner, ref


def _present(choices, *, visual, timeout, remember_days=None):
    """Show the chooser; returns (pid, ref, application name, remember ticked)."""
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
    remember = None

    def accept(_button, owner, ref, name):
        ticked = remember is not None and remember.get_active()
        result.append((owner, ref, name, ticked))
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
        button.connect("clicked", accept, owner, ref, name)
        items.append(button)
    if remember_days:
        # Only the person at the desktop can tick this: agents have no input to the desktop.
        # A switch rather than Gtk.CheckButton: GTK 4 exposes no accessible action on check buttons,
        # which would make the chooser untestable with tests/window_chooser_driver.py.
        text = f"Remember this app for {remember_days} days (later selects of its only window skip this chooser)"
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.append(Gtk.Label(label=text, wrap=True, xalign=0, hexpand=True))
        remember = Gtk.Switch(valign=Gtk.Align.CENTER)
        remember.update_property([Gtk.AccessibleProperty.LABEL], [text])
        row.append(remember)
        outer.append(row)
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
