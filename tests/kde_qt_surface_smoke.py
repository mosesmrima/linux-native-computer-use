"""Record an isolated KWin desktop and verify the Qt window-local Codex turn."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from threading import Event

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gio, GLib, Gst, GdkPixbuf

from codex_app_server_smoke import call_item, scripted_home
from desktop_control.portal import DesktopPortal, MONITOR
from kde_portal_remote_smoke import approve
from kde_vercel_background_smoke import events, wait_until
from portal_capture_scope_smoke import private_lab
from qt_editor_smoke import document_root
from qt_surface_turn import EXPECTED_TEXT, SUCCESS, VisualTurn, capture, approve_qt_window

TYPING = ("I can keep taking meeting notes here. The agenda stays in my window while Codex edits the event "
          "details beside me. I still have the keyboard.")
MARKER = bytes((8, 166, 144))


def notes(directory):
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gdk

    def open_notes(app):
        win = Gtk.ApplicationWindow(application=app, title="My meeting notes")
        win.set_default_size(600, 650)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        win.set_child(layout)
        strip = Gtk.Box()
        strip.set_size_request(-1, 18)
        strip.add_css_class("evidence-strip")
        layout.append(strip)
        title = Gtk.Label(label="Meeting notes", xalign=0)
        title.add_css_class("note-title")
        layout.append(title)
        text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        text.set_left_margin(26)
        text.set_right_margin(26)
        text.set_top_margin(14)
        text.set_vexpand(True)
        layout.append(text)
        style = Gtk.CssProvider()
        style.load_from_string(".evidence-strip { background: #08a690; } .note-title { font: bold 28px Sans; padding: 22px 26px 12px; } textview { font: 21px Sans; }")
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        buf = text.get_buffer()
        def changed(*_args):
            print(json.dumps([time.monotonic(), win.is_active(), buf.get_text(*buf.get_bounds(), True)]), file=log)
        buf.connect("changed", changed)
        win.connect("notify::is-active", changed)
        win.present()
        text.grab_focus()
    app = Gtk.Application(application_id="org.example.WindowSurfaceNotes")
    app.connect("activate", open_notes)
    with (directory / "foreground.jsonl").open("w", buffering=1) as log:
        app.run([])


def recorder(directory):
    # A distinct test-user process owns this monitor grant. The agent gets no seat or monitor.
    from desktop_control import _native_eis
    with DesktopPortal().start(devices=1, sources=MONITOR, prompt_timeout=30) as grant:
        fd = grant.connect_eis()
        try:
            sender = _native_eis.open(fd)
        finally:
            os.close(fd)
        node, _ = grant.require_stream(source_type=MONITOR)
        pw = grant.open_pipewire()
        Gst.init(None)
        pipe = Gst.parse_launch(f"pipewiresrc name=screen path={node} keepalive-time=80 ! queue ! videoconvert ! "
                                "videorate ! video/x-raw,format=I420,framerate=12/1 ! x264enc speed-preset=veryfast "
                                "tune=zerolatency bitrate=2300 ! h264parse ! mp4mux ! filesink name=file")
        pipe.get_by_name("screen").set_property("fd", pw)
        pipe.get_by_name("file").set_property("location", str(directory / "kwin.mp4"))
        try:
            (directory / "user-ready").touch()
            wait_until((directory / "record-now").exists, "Recorder did not start", 40)
            pipe.set_state(Gst.State.PLAYING)
            if pipe.get_state(10 * Gst.SECOND)[1] != Gst.State.PLAYING:
                raise RuntimeError("The KWin monitor recorder did not reach PLAYING")
            (directory / "recording").write_text(str(time.monotonic()))
            wait_until((directory / "type-now").exists, "The independently focused user never started typing", 40)
            continuous = (directory / "continuous-typing").exists()
            typed = []
            until = time.monotonic() + 155
            while True:
                if continuous:
                    if typed and (directory / "finish-typing").exists():
                        break
                    if time.monotonic() >= until:
                        raise RuntimeError("Configured turn exceeded foreground typing deadline")
                    paragraph = TYPING + " "
                    char = paragraph[len(typed) % len(paragraph)]
                else:
                    if len(typed) == len(TYPING):
                        break
                    char = TYPING[len(typed)]
                code, shift = _native_eis.resolve_key(sender, ord(char))
                if shift:
                    _native_eis.emit(sender, "key", 42, 1)
                for state in (1, 0):
                    _native_eis.emit(sender, "key", code, state)
                if shift:
                    _native_eis.emit(sender, "key", 42, 0)
                typed.append(char)
                time.sleep(.11)
            (directory / "typed-value.txt").write_text("".join(typed))
            (directory / "typed").touch()
            wait_until((directory / "end-recording").exists, "Recorder did not finish", 35)
            pipe.send_event(Gst.Event.new_eos())
            msg = pipe.get_bus().timed_pop_filtered(8*Gst.SECOND, Gst.MessageType.EOS|Gst.MessageType.ERROR)
            if msg is None or msg.type != Gst.MessageType.EOS:
                raise RuntimeError("Video did not finalize")
        finally:
            pipe.set_state(Gst.State.NULL)
            os.close(pw)


def tile(directory, qt_pid, human_pid):
    script = directory / "window-layout.js"
    # The compositor's test driver can arrange the fixture desktop. The turn cannot access KWin scripting.
    script.write_text(f"""
    for (const w of workspace.windowList()) {{
      const g = w.frameGeometry;
      if (w.pid === {qt_pid} || w.pid === {human_pid}) {{
        g.x = w.pid === {qt_pid} ? 6 : 660; g.y = 15;
        g.width = w.pid === {qt_pid} ? 644 : 610; g.height = 690;
        w.frameGeometry = g;
        if (w.pid === {human_pid}) workspace.activeWindow = w;
      }}
    }}
    """)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def call(path, interface, method, args=None):
        return bus.call_sync("org.kde.KWin", path, interface, method, args, None, 0, 4000, None).unpack()
    index, = call("/Scripting", "org.kde.kwin.Scripting", "loadScript", GLib.Variant("(ss)",(str(script),"layoutdemo")))
    if index < 0:
        raise RuntimeError("Could not register the private KWin layout")
    call(f"/Scripting/Script{index}", "org.kde.kwin.Script", "run")


def focus_notes(directory, human_pid):
    script = directory / "resume-notes.js"
    script.write_text(f"for (const w of workspace.windowList()) if(w.pid === {human_pid}) workspace.activeWindow=w;")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    index, = bus.call_sync("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript",
        GLib.Variant("(ss)", (str(script), "resumenotes")), None, 0, 3000, None).unpack()
    bus.call_sync("org.kde.KWin", f"/Scripting/Script{index}", "org.kde.kwin.Script", "run",
                  None, None, 0, 3000, None)
    wait_until(lambda: events(directory) and events(directory)[-1][1], "The human editor did not regain focus")


def caption_video(directory, output, actions, verified, *, live_model=False):
    from record_codex_edit import stamp
    start = float((directory / "recording").read_text())
    seconds = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", str(directory / "kwin.mp4")], text=True))
    stages = [(0, "Approve the FeatherPad window to begin the Codex turn.")]
    captions = {
        "window_capture": "Codex captures only the approved FeatherPad window.",
        "window_click": "Codex clicks inside FeatherPad while typing continues in Meeting notes.",
        "window_type": "Codex enters text in FeatherPad. The foreground keyboard stays in Meeting notes.",
        "window_observe": "Codex reads FeatherPad’s document text and its Save control.",
        "window_press": "Codex activates Save in FeatherPad.",
    }
    for timestamp, name in actions:
        label = captions[name]
        if stages[-1][1] != label:
            stages.append((timestamp - start, label))
    stages.append((verified - start, "Saved and verified against the file on disk."))
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 808
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Head,DejaVu Sans,19,&H00BFE9C2,&H00FFFFFF,&H0,&H0,-1,0,0,0,100,100,0,0,1,0,0,7,20,20,731,1
Style: Body,DejaVu Sans,22,&H00FFFFFF,&H00FFFFFF,&H0,&H0,0,0,0,0,100,100,0,0,1,0,0,7,20,20,761,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    title = "KDE Wayland   |   Signed-in Codex model, FeatherPad and GTK" if live_model else "KDE Wayland   |   FeatherPad and GTK"
    events = [f"Dialogue: 0,{stamp(0)},{stamp(seconds)},Head,,0,0,0,,{title}"]
    for i, (when, label) in enumerate(stages):
        end = stages[i+1][0] if i+1 < len(stages) else seconds
        if when < end:
            events.append(f"Dialogue: 0,{stamp(when)},{stamp(end)},Body,,0,0,0,,{label}")
    (directory / "actions.ass").write_text(header + "\n".join(events) + "\n")
    agent_cues = [
        f"Dialogue: 0,{stamp(0)},{stamp(2.5)},Head,,0,0,0,,Codex window capture",
        f"Dialogue: 0,{stamp(0)},{stamp(2.5)},Body,,0,0,0,,The final PNG the agent received contains only the approved FeatherPad window.",
    ]
    (directory / "agent.ass").write_text(header + "\n".join(agent_cues) + "\n")
    graph = ("[0:v]fps=12,pad=1280:808:0:0:color=0x16212c,ass=actions.ass,setsar=1[desktop];"
             "[1:v]fps=12,pad=1280:808:(ow-iw)/2:(720-ih)/2:color=0x16212c,ass=agent.ass,setsar=1[agent];"
             "[desktop][agent]concat=n=2:v=1:a=0[v]")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", "kwin.mp4", "-loop", "1", "-framerate",
                    "12", "-t", "2.5", "-i", "agent-after.png", "-filter_complex", graph, "-map", "[v]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(output)], cwd=directory, check=True)



def revocation_trial(directory, mode, host, qt, launcher):
    """Hold the model after capture. A Stop or target exit must end the host before a queued click."""
    held, release = Event(), Event()

    def model(body):
        count = sum(item.get("type") == "function_call_output" for item in body["input"])
        if count == 0:
            return call_item(0, "window_capture", {})
        if count != 1:
            raise RuntimeError("A revoked visual command returned to the model")
        frame, width, height = capture(body, 0, directory / f"{mode}-before.png")
        held.set()
        release.wait(20)
        return call_item(1, "window_click", {"frame": frame, "x": width//2, "y": height//2})

    with scripted_home(model) as home:
        client = host(home)
        approve_qt_window(qt.pid, client)
        try:
            if not held.wait(12):
                raise RuntimeError(f"The {mode} trial did not receive a window frame")
            if mode == "stop":
                subprocess.run([launcher, "stop"], capture_output=True, text=True, check=True, timeout=10)
            else:
                qt.terminate()
                qt.wait(timeout=6)
            _, stderr = client.communicate(timeout=9)
            if not client.returncode or not any(word in stderr.lower() for word in ("closed", "ended", "revoked", "lost", "no longer")):
                raise RuntimeError(f"The visual host survived {mode} or failed unexpectedly: {stderr}")
        finally:
            release.set()


def run(directory, compositor_pid):
    backend = private_lab(directory, compositor_pid)
    if not backend.endswith(".kde"):
        raise RuntimeError("Run this in the private KWin lab")
    output = Path(os.environ["DESKTOP_CONTROL_TEST_KDE_VISUAL_RECORD"]).absolute()
    if output.exists():
        raise RuntimeError("Choose a fresh MP4 output path")
    target = directory / "Event details.txt"
    target.touch()
    launcher = os.environ["DESKTOP_CONTROL_TEST_WINDOW_COMMAND"]
    with ExitStack() as stack:
        def launch(argv, **options):
            child = stack.enter_context(subprocess.Popen(argv, **options))
            stack.callback(child.terminate)
            return child
        def host(model_home):
            return launch([launcher, "--visual", "--pid", str(qt.pid), "--prompt", "Write the event details and save."],
                          env={**os.environ, "CODEX_HOME": str(model_home)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        spectator = launch([sys.executable, __file__, "--recorder", str(directory), str(compositor_pid)])
        approve(backend)
        wait_until((directory / "user-ready").exists, "The monitor recorder did not obtain its own grant")
        config = Path(os.environ["XDG_CONFIG_HOME"], "featherpad", "fp.conf")
        config.parent.mkdir(exist_ok=True)
        config.write_text('[window]\nsize=@Size(640 650)\n[text]\nfont="DejaVu Sans,17,-1,5,400,0,0,0,0,0"\n')
        qt = launch([launcher, "launch", os.environ.get("DESKTOP_CONTROL_TEST_FEATHERPAD","featherpad"), "--standalone", str(target)])
        document_root(qt.pid, target.name)
        human = launch([sys.executable, __file__, "--notes", str(directory), str(compositor_pid)])
        wait_until(lambda: any(active for _,active,_ in events(directory)), "The human editor did not map")
        tile(directory, qt.pid, human.pid)
        time.sleep(.6)
        (directory / "record-now").touch()
        wait_until((directory / "recording").exists, "No PipeWire recording started")
        visual = VisualTurn(directory)
        with scripted_home(visual) as home:
            client = host(home)
            approve_qt_window(qt.pid, client)
            if not visual.ready.wait(timeout=12):
                raise RuntimeError(f"Codex visual provider did not start: {visual.error}, " +
                                   (client.stderr.read() if client.poll() is not None else "waiting"))
            # Explicitly return the simulated user's focus after consent made the approved app active.
            # A fresh layout script moves no windows and activates only the foreground typing app.
            focus_notes(directory, human.pid)
            (directory / "type-now").touch()
            wait_until(lambda: any(value for _,_,value in events(directory)), "No user keystroke was delivered")
            visual.proceed.set()
            out,err = client.communicate(timeout=40)
            if client.returncode or json.loads(out)["response"] != SUCCESS:
                raise RuntimeError(f"Codex visual turn failed: {visual.error}, {err}")
        if target.read_text().rstrip("\n") != EXPECTED_TEXT:
            raise RuntimeError("Independent file read differs from the editor turn")
        verified = time.monotonic()
        wait_until((directory / "typed").exists, "The human keyboard input did not finish", 20)
        entered = events(directory)
        first = next(i for i, (_,_,value) in enumerate(entered) if value)
        if entered[-1][2] != TYPING or not all(active for _,active,_ in entered[first:]):
            raise RuntimeError("Foreground text or focus changed unexpectedly")
        if not all(entered[first][0] <= t <= entered[-1][0] for t, action in visual.actions if action == "window_type"):
            raise RuntimeError("Agent text actions and user typing did not overlap")
        for name in ("before","after"):
            picture = GdkPixbuf.Pixbuf.new_from_file(str(directory / f"agent-{name}.png"))
            if picture.get_pixels().count(MARKER) > 8 or picture.get_width() > 755 or picture.get_height() > 725:
                raise RuntimeError("The approved Qt window frame includes the sibling or exceeds its bounds")
        time.sleep(1)
        (directory / "end-recording").touch()
        if spectator.wait(timeout=12):
            raise RuntimeError("The separate desktop recorder failed")
        monitor_frame = directory / "whole-desktop.png"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "3", "-i", str(directory / "kwin.mp4"),
                        "-frames:v", "1", str(monitor_frame)], check=True)
        full = GdkPixbuf.Pixbuf.new_from_file(str(monitor_frame))
        if full.get_width() != 1280 or full.get_height() != 720:
            raise RuntimeError("The spectator recording lost the complete private KWin monitor")
        # The viewer must see our teal header strip. Lossy H.264 may alter its RGB values slightly.
        monitor_pixels, stride, channels = full.get_pixels(), full.get_rowstride(), full.get_n_channels()
        samples = [monitor_pixels[y*stride+x*channels:y*stride+x*channels+3] for x in range(750, 1150, 25)
                   for y in range(25, 120, 3)]
        if sum(all(abs(value-mark)<10 for value,mark in zip(pixel, MARKER)) for pixel in samples) < 8:
            raise RuntimeError("The full monitor lacks the foreground marker used to verify target-only frames")
        from qt_visual_revocation import verify
        verify(directory, qt, [launcher, "--pid", str(qt.pid)], target)
        for mode in ("stop", "close"):
            revocation_trial(directory, mode, host, qt, launcher)
        if target.read_text().rstrip("\n") != EXPECTED_TEXT or events(directory)[-1][2] != TYPING:
            raise RuntimeError("A revoked turn changed one of the applications")
        caption_video(directory, output, visual.actions, verified)
        print(f"PASS: KWin Codex approved-window PNG, target-local click/text, exact file readback and {len(TYPING)} "
              f"foreground keyboard characters verified; recorded to {output}",flush=True)

if __name__ == "__main__":
    if sys.argv[1].startswith("--"):
        folder, kwin = Path(sys.argv[2]), int(sys.argv[3])
        private_lab(folder, kwin)
        (recorder if sys.argv[1] == "--recorder" else notes)(folder)
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]))
