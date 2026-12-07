"""Verify a configured Codex model reads a nonce from an image before typing it."""

import json
import os
import secrets
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from desktop_control.semantics import application_for_pid
from gnome_qt_surface_video import recorder, finish_video, prepare_foreground_keyboard, Gst, Gio
from gnome_compositor_smoke import call, REMOTE, REMOTE_PATH
from gnome_vercel_window_smoke import launch
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import document_root, focus_private_gnome_window
from qt_surface_turn import approve_qt_window
from semantic_window_smoke import BINDING, BINDING_PATH, SHELL


def run_host(pid, log):
    from types import SimpleNamespace
    from desktop_control.codex_window import run

    def track(name):
        with log.open("a") as handle:
            print(json.dumps([time.monotonic(), name]), file=handle)
    prompt = ("Use window_capture to read the reference code printed on the only line of the document. "
              "Click in the editor below the line so the caret goes to the end. With window_type append "
              "a space, a slash, a space and the same code. For example if you saw TEST you would "
              "append ' / TEST'. Use only the image for reading the code. After typing, you may use the "
              "accessible Save button to save. Verify the result in a final window_capture.")
    args = SimpleNamespace(pid=pid, accessibility="vercel", window=None, visual=True,
                           monitor=None, timeout=125, codex="/usr/lib/chatgpt/resources/codex", prompt=prompt)
    print(json.dumps(run(args, on_tool_result=track)), flush=True)


def run(directory, compositor_pid, movie):
    if private_lab(directory, compositor_pid) != "org.freedesktop.impl.portal.desktop.gnome" or movie.exists():
        raise RuntimeError("Choose a new movie filename and the private GNOME runner")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    code = f"MAPLE-{secrets.randbelow(9000) + 1000}"
    document = directory / "Reference.txt"
    document.write_text(code)
    settings = directory / "config" / "featherpad"
    settings.mkdir(mode=0o700, exist_ok=True)
    (settings / "fp.conf").write_text('[text]\nfont="Monospace,17,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"\n')
    trace = directory / "model-tools.log"
    with ExitStack() as stack:
        qt = launch(stack, [os.environ["DESKTOP_CONTROL_TEST_FEATHERPAD"], "--standalone", str(document)],
                    env={**os.environ, "QT_QPA_PLATFORM": "wayland", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
                         "QT_QPA_GENERIC_PLUGINS": "native-window-bridge"})
        document_root(qt.pid, document.name)
        peer = launch(stack, [sys.executable, "tests/gnome_qt_surface_video.py", "--notes", str(directory)])
        application_for_pid(peer.pid)
        for proc, x in ((qt, 12), (peer, 650)):
            call(bus, SHELL, BINDING_PATH, BINDING, "PlaceOnlyWindowOfProcess", "(uiiii)", proc.pid, x, 56, 614, 670)
        record = recorder(bus, stack, directory)
        begin = time.monotonic()
        host = launch(stack, [sys.executable, __file__, "--host", str(qt.pid), str(trace)],
                      text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        approve_qt_window(qt.pid, host)
        focus_private_gnome_window(peer.pid)
        session, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
        iface = REMOTE + ".Session"
        call(bus, REMOTE, session, iface, "Start")
        stack.callback(call, bus, REMOTE, session, iface, "Stop")
        press, field = prepare_foreground_keyboard(bus, session, directory)
        focus_log = directory / "focus.log"
        baseline = len(focus_log.read_text().splitlines())
        typing_start = time.monotonic()
        prose = "my notes stay here while codex edits the reference.\n"
        typed = ""
        while host.poll() is None:
            if time.monotonic() - begin > 150:
                raise RuntimeError("Configured model exceeded the test deadline")
            ch = prose[len(typed) % len(prose)]
            press(0xff0d if ch == "\n" else ord(ch))
            typed += ch
            time.sleep(.12)
        out, err = host.communicate(timeout=5)
        if host.returncode:
            raise RuntimeError(err)
        timeline = [json.loads(line) for line in trace.read_text().splitlines()]
        names = [name for _, name in timeline]
        first_write = names.index("window_type")
        if (names[:1] != ["window_capture"] or "window_click" not in names[:first_write]
                or set(names[:first_write]) - {"window_capture", "window_click"}
                or "window_capture" not in names[first_write+1:] or "window_set_text" in names
                or not typed or timeline[first_write][0] <= typing_start
                or "0" in focus_log.read_text().splitlines()[baseline:]
                or document.read_text().rstrip("\n") != f"{code} / {code}" or field.read_text() != typed):
            raise RuntimeError(f"Pixel-only readback failed: {names}, file {document.read_text()!r}, foreground {field.read_text()!r}, sent {typed!r}")
        marks = [(0, "Approving a single document for the configured Codex model")]
        labels = {"window_capture": "Model received the approved document image",
                  "window_click": "Model clicked a point in the document image",
                  "window_type": "Model typed the code it read from the image",
                  "window_observe": "Model inspected the document controls",
                  "window_press": "Model activated the observed button"}
        marks += [(t-begin, labels[name]) for t, name in timeline]
        marks.append((time.monotonic()-begin, f"Verified the saved code and all {len(typed)} foreground characters"))
        time.sleep(2)
        duration = time.monotonic() - begin
        record.send_event(Gst.Event.new_eos())
        msg = record.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        if msg is None or msg.type != Gst.MessageType.EOS:
            raise RuntimeError("The real model recording could not be finalized")
        record.set_state(Gst.State.NULL)
    finish_video(directory, movie, marks, duration)
    print(f"PASS: configured model read {code} from the image, clicked, typed, saved and recaptured. "
          f"Foreground peer received {len(typed)} characters. {names}", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--host":
        run_host(int(sys.argv[2]), Path(sys.argv[3]))
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]).resolve())
