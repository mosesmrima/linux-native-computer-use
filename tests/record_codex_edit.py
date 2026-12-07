"""Record a genuine configured-model Codex turn on a disposable Wayland desktop."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gio, Gst

from desktop_control.codex_window import run as run_turn
from desktop_control.semantics import AccessibleRef
from gnome_compositor_smoke import SCREEN, SCREEN_PATH, call, wait_for_nodes
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import document_root, focus_private_gnome_window


def stamp(seconds):
    cs = int(max(seconds, 0) * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def record(directory, compositor_pid, output):
    private_lab(directory, compositor_pid)
    if os.environ["XDG_CURRENT_DESKTOP"] != "GNOME" or output.exists():
        raise RuntimeError("Choose a new MP4 filename and use the private GNOME runner")
    score = directory / "Soundcheck.txt"
    score.write_text("Soundcheck pending\n", encoding="utf-8")
    expected = "Soundcheck complete"
    prompt = 'Read the open document, replace its contents with "Soundcheck complete", press Save, and verify.'
    raw = directory / "desktop.mp4"
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    Gst.init(None)
    with ExitStack() as resources:
        qt = resources.enter_context(subprocess.Popen(
            [os.environ["DESKTOP_CONTROL_TEST_FEATHERPAD"], "--standalone", str(score)],
            env={**os.environ, "QT_QPA_PLATFORM": "wayland", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1"}))
        resources.callback(qt.terminate)
        _, root = document_root(qt.pid, score.name)
        ref = AccessibleRef.from_node(root)
        focus_private_gnome_window(qt.pid)

        # Only the lab recorder receives the test compositor's monitor stream.
        # The agent sees the three normal window tools for the selected Qt root.
        iface = SCREEN + ".Session"
        session, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession", "(a{sv})", {})
        resources.callback(call, bus, SCREEN, session, iface, "Stop")
        stream, = call(bus, SCREEN, session, iface, "RecordMonitor", "(sa{sv})", "Meta-0", {})
        node = wait_for_nodes(bus, session, stream, service=SCREEN)
        pipeline = Gst.parse_launch(
            f"pipewiresrc path={node} keepalive-time=100 do-timestamp=true ! "
            "queue ! videoconvert ! videorate ! video/x-raw,format=I420,framerate=10/1 ! "
            "x264enc speed-preset=ultrafast tune=zerolatency bitrate=1600 ! h264parse ! "
            "mp4mux ! filesink name=recording")
        pipeline.get_by_name("recording").set_property("location", str(raw))
        resources.callback(pipeline.set_state, Gst.State.NULL)
        pipeline.set_state(Gst.State.PLAYING)
        if pipeline.get_state(8 * Gst.SECOND)[1] != Gst.State.PLAYING:
            raise RuntimeError("The compositor recording did not start")
        start = time.monotonic()
        timeline = [(0., "Task for Codex App Server", prompt)]

        def log(title, body):
            timeline.append((time.monotonic() - start, title, body))

        actions = []
        def observed(name):
            actions.append(name)
            log("Installed Codex engine  /  " + name, {
                "window_observe": "Read the selected editor window through AT-SPI.",
                "window_set_text": "The Qt provider accepted the document edit.",
                "window_press": "The Qt provider accepted the observed button action.",
            }[name])

        time.sleep(3)
        args = SimpleNamespace(pid=qt.pid, window=(ref.provider, ref.path), prompt=prompt, timeout=145,
                               monitor=None, codex=os.environ.get("DESKTOP_CONTROL_TEST_CODEX", "codex"))
        response = run_turn(args, on_tool_result=observed)["response"]
        saved = score.read_text(encoding="utf-8")
        if (saved not in (expected, expected + "\n") or not {"window_observe", "window_set_text", "window_press"}
                <= set(actions) or expected.casefold() not in response.casefold()):
            raise RuntimeError(f"The model did not verify the requested file edit: {actions}, {saved!r}, {response!r}")
        log("Independent verification", f'Saved file contents: "{saved.strip()}"')
        time.sleep(5)
        duration = time.monotonic() - start
        pipeline.send_event(Gst.Event.new_eos())
        message = pipeline.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        if message is None or message.type != Gst.MessageType.EOS:
            raise RuntimeError("The recording did not finalize cleanly")
        pipeline.set_state(Gst.State.NULL)
    import textwrap
    subs = directory / "actions.ass"
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1024
PlayResY: 908
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Heading,DejaVu Sans,23,&H9BEAC6,&HFFFFFF,&H000000,&H000000,-1,0,0,0,100,100,0,0,1,0,0,7,24,20,782,1
Style: Body,DejaVu Sans,23,&HFFFFFF,&HFFFFFF,&H000000,&H000000,0,0,0,0,100,100,0,0,1,0,0,7,24,20,822,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    cues = [header]
    for i, (when, name, body) in enumerate(timeline):
        end = timeline[i + 1][0] if i + 1 < len(timeline) else duration
        body = r"\N".join(textwrap.wrap(body, 76))
        for style, text in (("Heading", name), ("Body", body)):
            cues.append(f"Dialogue: 0,{stamp(when)},{stamp(end)},{style},,0,0,0,,{text}")
    subs.write_text("\n".join(cues) + "\n")
    # Keep every recorded pixel and place the tool trace in its own band.
    vf = "pad=iw:ih+140:0:0:color=0x15202c,ass=actions.ass"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(raw), "-vf", vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(output)], cwd=directory, check=True)
    print("PASS: recorded and verified the configured model editing and saving in FeatherPad", flush=True)
    print("MEASURED: " + json.dumps({"actions": actions, "duration": round(duration, 2), "saved": saved,
                                     "model_response": response}), flush=True)


if __name__ == "__main__":
    record(Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]).resolve())
