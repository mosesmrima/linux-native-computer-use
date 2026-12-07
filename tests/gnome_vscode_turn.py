"""Run the installed Codex host against stock VS Code and verify its autosaved file."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import time

from gi.repository import Gio

sys.path.insert(0, str(Path(__file__).resolve().parent / "compositor-seat"))
from vscode_editor import PROMPT, check_saved, open_document
from gnome_compositor_smoke import REMOTE, REMOTE_PATH, call
from gnome_qt_surface_video import Gst, prepare_foreground_keyboard, recorder
from gnome_turn import approve, operator_click, place_window
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import focus_private_gnome_window


def run(directory):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    owner, = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                  "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
    private_lab(directory, owner)
    host_binary = Path(os.environ.get("COMPOSITOR_CODEX_WINDOW", Path.home() / ".local/bin/codex-window"))
    with ExitStack() as stack:
        editor, document, title = open_document(stack, directory)
        place_window(bus, editor, 12, width=840, stable=True)
        foreground = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        place_window(bus, foreground, 604, width=664, stable=True)
        focus_private_gnome_window(foreground.pid)
        operator_click(bus, 1040., 220.)
        monitor = recorder(bus, stack, directory)
        def finish_recording():
            monitor.send_event(Gst.Event.new_eos())
            end = monitor.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            monitor.set_state(Gst.State.NULL)
            if not end or end.type != Gst.MessageType.EOS:
                raise RuntimeError("The independent monitor recording failed")
        stack.callback(finish_recording)
        host = launch(stack, [str(host_binary), "--compositor", "--trace-actions", "--timeout", "155",
                              "--prompt", PROMPT], stdout=stack.enter_context((directory / "host.log").open("w")),
                      stderr=subprocess.STDOUT)
        approve(title, owner, alternate_title="Visual Studio Code", host_log=directory / "host.log")
        operator_click(bus, 1040., 220.)
        focus_private_gnome_window(foreground.pid)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        interface = REMOTE + ".Session"
        call(bus, REMOTE, session, interface, "Start")
        stack.callback(call, bus, REMOTE, session, interface, "Stop")
        press, field = prepare_foreground_keyboard(bus, session, directory)
        focus = directory / "focus.log"
        baseline = len(focus.read_text().splitlines())
        sentence = "i am writing in my own notes.\n"
        sent = ""
        limit = time.monotonic() + 165
        (directory / "peer-start").write_text(str(time.time_ns() // 1_000_000))
        while host.poll() is None and time.monotonic() < limit:
            ch = sentence[len(sent) % len(sentence)]
            press(0xff0d if ch == "\n" else ord(ch))
            sent += ch
            time.sleep(.13)
        (directory / "peer-finish").write_text(str(time.time_ns() // 1_000_000))
        check_saved(directory)
        if host.poll() != 0 or not sent or field.read_text() != sent:
            raise RuntimeError(f"Real editor check failed: file={document.read_text()!r}, "
                               f"foreground={len(field.read_text())}/{len(sent)}, status={host.poll()}")
        if "0" in focus.read_text().splitlines()[baseline:]:
            raise RuntimeError("The foreground editor lost keyboard focus during the Codex edit")
        print(f"PASS: installed Codex host edited the open stock VS Code file; verified its autosaved bytes, "
              f"all {len(sent)} foreground characters, retained focus and monitor recording", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
