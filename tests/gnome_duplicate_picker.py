"""Select one of two identical titles from its live thumbnail in private Shell."""
from contextlib import ExitStack
from pathlib import Path
import sys
import time
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gio, GLib, Gtk, Gdk, GdkPixbuf

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from desktop_control.compositor_trial import WindowGrant
from desktop_control.semantics import Atspi, application_for_pid, elements
from gnome_compositor_smoke import SCREEN, SCREEN_PATH, call, wait_for_nodes
from gnome_qt_surface_video import Gst
from gnome_turn import operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab


def app(color):
    gtk = Gtk.Application()
    def create(application):
        window = Gtk.ApplicationWindow(application=application, title="Untitled")
        field = Gtk.Box()
        field.add_css_class("picker-sample")
        style = Gtk.CssProvider()
        style.load_from_string(".picker-sample {background: #" + color + ";}")
        Gtk.StyleContext.add_provider_for_display(window.get_display(), style, 800)
        window.set_child(field)
        window.present()
    gtk.connect("activate", create)
    gtk.run([])


def screenshot(bus, path):
    Gst.init(None)
    session, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession", "(a{sv})", {})
    try:
        stream, = call(bus, SCREEN, session, SCREEN + ".Session", "RecordMonitor", "(sa{sv})",
                       "Meta-0", {"cursor-mode": GLib.Variant("u", 0)})
        node = wait_for_nodes(bus, session, stream, service=SCREEN)
        p = Gst.parse_launch(f"pipewiresrc path={node} keepalive-time=100 ! videoconvert ! "
                             "pngenc snapshot=true ! appsink name=image sync=false")
        p.set_state(Gst.State.PLAYING)
        try:
            sample = p.get_by_name("image").emit("try-pull-sample", 8 * Gst.SECOND)
            if not sample:
                raise RuntimeError("Independent monitor image unavailable")
            buf = sample.get_buffer()
            path.write_bytes(buf.extract_dup(0, buf.get_size()))
        finally:
            p.set_state(Gst.State.NULL)
    finally:
        call(bus, SCREEN, session, SCREEN + ".Session", "Stop")


def inspect(path):
    image = GdkPixbuf.Pixbuf.new_from_file(str(path))
    pixels = image.get_pixels()
    def count(color, rect):
        rgb = bytes.fromhex(color)
        if image.get_has_alpha():
            rgb += b"\xff"
        total = 0
        for y in range(max(0, rect.y), min(image.get_height(), rect.y + rect.height)):
            start = y * image.get_rowstride() + max(0,rect.x) * image.get_n_channels()
            end = y * image.get_rowstride() + min(image.get_width(),rect.x + rect.width) * image.get_n_channels()
            total += pixels[start:end].count(rgb * 4)
        return total
    return count


def controller(directory):
    grant = WindowGrant()
    try:
        grant.request()
        frame, = grant.call("Capture")
        (directory / "selected.png").write_bytes(bytes(frame["png"]))
    finally:
        grant.stop()


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    shell, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                  "org.freedesktop.DBus", "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, shell)
    with ExitStack() as stack:
        colors = ("c43a28", "168349")
        for x, color in zip((12,650), colors):
            target = launch(stack, [sys.executable, __file__, "app", color])
            place_window(bus, target, x)
        host = launch(stack, [sys.executable, __file__, "controller", str(directory)])
        provider = application_for_pid(shell)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                nodes = [node for node, _ in elements(provider, limit=2000)]
                buttons = [node for node in nodes if node.get_role() == Atspi.Role.PUSH_BUTTON and
                           (node.get_name() or "").startswith("Untitled,")]
                origin = f"Local process {host.pid} is requesting"
                if len(buttons) == 2 and any((node.get_name() or "").startswith(origin) for node in nodes):
                    break
            except GLib.Error:
                pass
            time.sleep(.15)
        else:
            raise RuntimeError("Missing duplicate-title choices or authenticated requester PID")
        time.sleep(.5)
        snapshot = directory / "picker.png"
        screenshot(bus, snapshot)
        count = inspect(snapshot)
        chosen = None
        seen = set()
        for button in buttons:
            rect = button.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
            matches = [c for c in colors if count(c, rect) > 30]
            if len(matches) != 1:
                raise RuntimeError(f"Expected exactly one preview color in {rect.x} {rect.y} {rect.width}x{rect.height}: {matches}")
            seen.add(matches[0])
            if matches[0] == colors[1]:
                chosen = rect
        if seen != set(colors) or chosen is None:
            raise RuntimeError("The live previews did not distinguish the two windows")
        operator_click(bus, chosen.x + chosen.width / 2, chosen.y + chosen.height / 2)
        if host.wait(timeout=10):
            raise RuntimeError("The grant owner could not capture the selected window")
        image = directory / "selected.png"
        result = GdkPixbuf.Pixbuf.new_from_file(str(image))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = 0, 0, result.get_width(), result.get_height()
        count = inspect(image)
        if count(colors[1],rect) < 30 or count(colors[0],rect):
            raise RuntimeError("Captured window did not match the selected live preview")
        print("PASS: the picker showed the verified controller PID, identically titled windows had "
              "distinct live preview pixels and only the "
              "window chosen by its green thumbnail appeared in the controller capture", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "app":
        app(sys.argv[2])
    elif sys.argv[1] == "controller":
        controller(Path(sys.argv[2]))
    else:
        run(Path(sys.argv[2]))
