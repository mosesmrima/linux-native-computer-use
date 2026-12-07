"""Record an isolated GNOME monitor while one Qt window grants Codex control."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gst

from codex_app_server_smoke import scripted_home
from desktop_control.semantics import application_for_pid
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, SCREEN, SCREEN_PATH, call, wait_for_nodes
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import document_root, focus_private_gnome_window
from qt_surface_turn import EXPECTED_TEXT, SUCCESS, VisualTurn, approve_qt_window
from qt_visual_revocation import verify as verify_revocation
from record_codex_edit import stamp
from semantic_window_smoke import BINDING, BINDING_PATH, SHELL


def notes(directory):
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    app = Gtk.Application(application_id="org.example.NativeUserNotes")
    def activate(application):
        window = Gtk.ApplicationWindow(application=application, title="My notes",
                                       default_width=580, default_height=545)
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=22, right_margin=22,
                            top_margin=18, bottom_margin=18)
        buf = view.get_buffer()
        def changed(b):
            (directory / "user-text").write_text(b.get_text(b.get_start_iter(), b.get_end_iter(), False))
        buf.connect("changed", changed)
        def focus(widget, _):
            with (directory / "focus.log").open("a") as log:
                print(int(widget.is_active()), file=log)
        window.connect("notify::is-active", focus)
        style = Gtk.CssProvider()
        style.load_from_string("textview { font-size: 20px; } textview text { background: #fbf2ff; color: #331f3f; }")
        Gtk.StyleContext.add_provider_for_display(window.get_display(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window.set_child(view)
        window.present()
        view.grab_focus()
    app.connect("activate", activate)
    return app.run([])


def recorder(bus, stack, directory):
    Gst.init(None)
    session, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession", "(a{sv})", {})
    stack.callback(call, bus, SCREEN, session, SCREEN + ".Session", "Stop")
    stream, = call(bus, SCREEN, session, SCREEN + ".Session", "RecordMonitor", "(sa{sv})", "Meta-0",
                   {"cursor-mode": GLib.Variant("u", 1)})
    node = wait_for_nodes(bus, session, stream, service=SCREEN)
    p = Gst.parse_launch(f"pipewiresrc path={node} keepalive-time=66 do-timestamp=true ! queue ! "
                         "videoconvert ! videorate ! video/x-raw,format=I420,framerate=15/1 ! "
                         "x264enc speed-preset=ultrafast tune=zerolatency bitrate=2600 ! h264parse ! "
                         "mp4mux ! filesink name=movie")
    p.get_by_name("movie").set_property("location", str(directory / "monitor.mp4"))
    stack.callback(p.set_state, Gst.State.NULL)
    p.set_state(Gst.State.PLAYING)
    if p.get_state(10 * Gst.SECOND)[1] != Gst.State.PLAYING:
        raise RuntimeError("Independent compositor recording failed to start")
    return p


def finish_video(directory, output, marks, duration):
    subs = ["""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 888
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Role,DejaVu Sans,18,&HD4ECD3,&HFFFFFF,&H000000,&H000000,-1,0,0,0,100,100,0,0,1,0,0,7,22,22,812,1
Style: Status,DejaVu Sans,24,&HFFFFFF,&HFFFFFF,&H000000,&H000000,0,0,0,0,100,100,0,0,1,0,0,7,22,22,841,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""]
    for x, text in [(22, "Left   ·   Codex in FeatherPad"), (662, "Right   ·   Simulated user typing in GTK")]:
        subs.append(f"Dialogue: 0,{stamp(0)},{stamp(duration)},Role,,0,0,0,," + r"{\pos(" + f"{x},812)" + "}" + text)
    for idx, (start, text) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else duration
        if end > start:
            subs.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Status,,0,0,0,,{text}")
    (directory / "track.ass").write_text("\n".join(subs))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", "monitor.mp4", "-vf",
                    "pad=iw:ih+88:0:0:color=0x14202b,ass=track.ass", "-an", "-c:v", "libx264", "-crf", "19",
                    "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
                   cwd=directory, check=True)


def prepare_foreground_keyboard(bus, session, directory):
    def press(symbol):
        # Queue both edges on the same connection before waiting. Waiting for
        # a round trip between edges can turn a tap into a held key under load.
        replies = []
        def finished(_connection, result, *_user_data):
            replies.append(result)
        for state in (True, False):
            bus.call(REMOTE, session, REMOTE + ".Session", "NotifyKeyboardKeysym",
                     GLib.Variant("(ub)", (symbol, state)), None, Gio.DBusCallFlags.NONE,
                     5000, None, finished)
        while len(replies) < 2:
            GLib.MainContext.default().iteration(True)
        for reply in replies:
            bus.call_finish(reply)
    text = directory / "user-text"
    deadline = time.monotonic() + 5
    while not text.exists() or not text.read_text():
        if time.monotonic() > deadline:
            raise RuntimeError("No foreground keyboard delivery")
        press(ord("z"))
        time.sleep(.13)
    for _ in text.read_text():
        press(0xff08)
    while text.read_text():
        if time.monotonic() > deadline:
            raise RuntimeError("The foreground editor did not finish setup")
        time.sleep(.02)
    return press, text


def run(directory, compositor_pid, output):
    if private_lab(directory, compositor_pid) != "org.freedesktop.impl.portal.desktop.gnome" or output.exists():
        raise RuntimeError("Use a new MP4 path on the private GNOME test compositor")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    path = directory / "Venue notes.txt"
    path.write_text("")
    settings = directory / "config" / "featherpad"
    settings.mkdir(mode=0o700, exist_ok=True)
    (settings / "fp.conf").write_text('[text]\nfont="Monospace,17,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"\n')
    with ExitStack() as stack:
        qt = launch(stack, [os.environ["DESKTOP_CONTROL_TEST_FEATHERPAD"], "--standalone", str(path)],
                    env={**os.environ, "QT_QPA_PLATFORM": "wayland", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
                         "QT_QPA_GENERIC_PLUGINS": "native-window-bridge"})
        document_root(qt.pid, path.name)
        peer = launch(stack, [sys.executable, __file__, "--notes", str(directory)])
        application_for_pid(peer.pid)
        focus_private_gnome_window(peer.pid)
        for proc, x in ((qt, 12), (peer, 650)):
            call(bus, SHELL, BINDING_PATH, BINDING, "PlaceOnlyWindowOfProcess", "(uiiii)", proc.pid, x, 56, 614, 670)
        time.sleep(.4)
        monitor = recorder(bus, stack, directory)
        zero = time.monotonic()
        timeline = [(0., "Granting Codex access to the open Venue notes document")]
        script = VisualTurn(directory)
        home = stack.enter_context(scripted_home(script))
        command = os.environ.get("DESKTOP_CONTROL_TEST_WINDOW_COMMAND")
        host_args = [command, "--pid", str(qt.pid)] if command else [
            sys.executable, "-m", "desktop_control", "codex-window", str(qt.pid), "--accessibility", "vercel"]
        host = launch(stack, [*host_args, "--visual", "--prompt", "Type the venue confirmation and save it."],
                      env={**os.environ, "CODEX_HOME": str(home)}, text=True,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stack.callback(script.proceed.set)
        approve_qt_window(qt.pid, host)
        if not script.ready.wait(12):
            raise RuntimeError(f"The model did not receive the visual tools: {script.error}, "
                               f"{host.stderr.read() if host.poll() is not None else ''}")
        focus_private_gnome_window(peer.pid)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        call(bus, REMOTE, session, REMOTE + ".Session", "Start")
        stack.callback(call, bus, REMOTE, session, REMOTE + ".Session", "Stop")

        press, text = prepare_foreground_keyboard(bus, session, directory)
        baseline = len((directory / "focus.log").read_text().splitlines())
        lines = ("i am drafting the guest list.\n", "first i will count the seats.\n",
                 "then i will check the invitations.\n", "my keyboard stays in this window.\n")
        prose = "".join(lines)
        sent = ""
        begin = time.monotonic()
        script.proceed.set()
        while host.poll() is None:
            if time.monotonic() - begin >= 60 or script.error:
                raise RuntimeError(f"Visual turn failed: {script.error}, actions {script.actions}")
            ch = prose[len(sent) % len(prose)]
            press(0xff0d if ch == "\n" else ord(ch))
            sent += ch
            time.sleep(.095)
        out, err = host.communicate(timeout=8)
        if host.returncode or json.loads(out)["response"] != SUCCESS:
            raise RuntimeError(f"The Codex turn failed: {err}, {script.error}")
        if not sent or not any(begin < t < time.monotonic() for t, name in script.actions if name == "window_type"):
            raise RuntimeError("Foreground input did not overlap background typing")
        if path.read_text() not in (EXPECTED_TEXT, EXPECTED_TEXT + "\n") or text.read_text() != sent:
            raise RuntimeError(f"Independent file or user-input check failed: {path.read_text()!r}, {text.read_text()!r}, {sent!r}")
        if "0" in (directory / "focus.log").read_text().splitlines()[baseline:]:
            raise RuntimeError("The unrelated foreground window lost keyboard focus")
        frames = [GdkPixbuf.Pixbuf.new_from_file(str(directory / f"agent-{when}.png"))
                  for when in ("before", "after")]
        for frame in frames:
            if not (570 < frame.get_width() <= 630 and 550 < frame.get_height() <= 680):
                raise RuntimeError("Model pixels did not match the independently positioned target window")
            rgb = frame.get_pixels()
            if rgb.count(bytes((251, 242, 255))) > 20:
                raise RuntimeError("The captured image contained the foreground GTK writing area")
        if frames[0].get_pixels() == frames[1].get_pixels():
            raise RuntimeError("The model's window capture did not change")
        timeline.extend((t - zero, title) for (t, name), title in zip(script.actions, [
            "Capturing the approved FeatherPad window", "Clicking inside the background document",
            "Typing into the opted-in Qt window", "Typing into the opted-in Qt window",
            "Typing into the opted-in Qt window", "Reading the editor’s accessibility tree",
            "Pressing the observed Save button", "Capturing the saved document"], strict=True))
        timeline.append((time.monotonic() - zero, f"Verified the saved file and all {len(sent)} foreground characters"))
        time.sleep(2.4)
        duration = time.monotonic() - zero
        monitor.send_event(Gst.Event.new_eos())
        message = monitor.get_bus().timed_pop_filtered(8 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        if message is None or message.type != Gst.MessageType.EOS:
            raise RuntimeError("Could not finalize GNOME recording")
        monitor.set_state(Gst.State.NULL)
        verify_revocation(directory, qt, host_args, path)
    finish_video(directory, output, timeline, duration)
    print(f"PASS: GNOME window-scoped capture, click, typing and Save; {len(sent)} independent keystrokes "
          f"with sustained focus. Recording {output}", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--notes":
        sys.exit(notes(Path(sys.argv[2])))
    run(Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]).resolve())
