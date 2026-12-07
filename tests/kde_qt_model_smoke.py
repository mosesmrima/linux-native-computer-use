"""Read a fresh visible code using a signed-in model and the installed KWin launcher."""
import base64
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import time
from contextlib import ExitStack


def traced_launcher(binary, pid, directory):
    # Load only release code for the host. Observe each tool result after its real
    # dispatch; the prompt, frames, permissions, Codex engine and result stay intact.
    command = Path(binary).resolve()
    sys.path.insert(0, str(command.parent))
    from desktop_control.codex_window import WindowTools
    original = WindowTools.dispatch

    def dispatch(tools, name, args):
        response = original(tools, name, args)
        if name == "window_capture":
            part, = [c for c in response if c["type"] == "inputImage"]
            png = base64.b64decode(part["imageUrl"].removeprefix("data:image/png;base64,"), validate=True)
            if not (directory / "agent-before.png").exists():
                (directory / "agent-before.png").write_bytes(png)
            (directory / "agent-after.png").write_bytes(png)
        with (directory / "completed-actions.jsonl").open("a") as log:
            print(json.dumps([time.monotonic(), name]), file=log)
        return response

    WindowTools.dispatch = dispatch
    prompt = ("Start with window_capture. Read the random reference printed in the one-line document from its pixels. "
              "Use window_click below that line so the caret moves to the end. Use window_type to append a space, a slash, "
              "a space, and the same reference. For example, if the original text were ABC, the final single line would be "
              "ABC / ABC. Do not read any semantic fields until after typing. Use the observed Save button to save. "
              "Verify your result with a final window_capture.")
    sys.argv = [str(command), "--visual", "--pid", str(pid), "--timeout", "130", "--prompt", prompt]
    runpy.run_path(str(command), run_name="__main__")


def run(directory, compositor_pid):
    from kde_qt_surface_smoke import (MARKER, GdkPixbuf, approve, caption_video, document_root, events,
                                      focus_notes, private_lab, tile, wait_until)
    from qt_surface_turn import approve_qt_window
    backend = private_lab(directory, compositor_pid)
    movie = Path(os.environ["DESKTOP_CONTROL_TEST_KDE_MODEL_RECORD"]).resolve()
    if not backend.endswith(".kde") or movie.exists():
        raise RuntimeError("Choose a fresh MP4 output in the private KWin runner")
    launcher = os.environ["DESKTOP_CONTROL_TEST_WINDOW_COMMAND"]
    desktop_helper = str(Path(__file__).with_name("kde_qt_surface_smoke.py"))
    code = f"CEDAR-{secrets.randbelow(9000)+1000}"
    target = directory / "Reference.txt"
    target.write_text(code)
    settings = Path(os.environ["XDG_CONFIG_HOME"], "featherpad", "fp.conf")
    settings.parent.mkdir(exist_ok=True)
    settings.write_text('[window]\nsize=@Size(640 650)\n[text]\nfont="DejaVu Sans Mono,17,-1,5,400,0,0,0,0,0"\n')
    (directory / "continuous-typing").touch()
    with ExitStack() as stack:
        def launch(args, **kwargs):
            proc = stack.enter_context(subprocess.Popen(args, **kwargs))
            stack.callback(proc.terminate)
            return proc
        record = launch([sys.executable, desktop_helper, "--recorder", str(directory), str(compositor_pid)])
        approve(backend)
        wait_until((directory / "user-ready").exists, "Test user did not get its own seat")
        qt = launch([launcher, "launch", "featherpad", "--standalone", str(target)])
        document_root(qt.pid, target.name)
        peer = launch([sys.executable, desktop_helper, "--notes", str(directory), str(compositor_pid)])
        wait_until(lambda: any(active for _,active,_ in events(directory)), "The foreground note app did not map")
        tile(directory, qt.pid, peer.pid)
        time.sleep(.6)
        (directory / "record-now").touch()
        wait_until((directory / "recording").exists, "The PipeWire recorder did not start")
        host = launch([sys.executable, "-I", __file__, "--host", launcher, str(qt.pid), str(directory)],
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        approve_qt_window(qt.pid, host)
        focus_notes(directory, peer.pid)
        (directory / "type-now").touch()
        out, err = host.communicate(timeout=145)
        verified = time.monotonic()
        (directory / "finish-typing").touch()
        if host.returncode:
            raise RuntimeError(f"Configured model turn did not complete: {err}")
        wait_until((directory / "typed").exists, "Foreground input did not stop")
        wait_until(lambda: events(directory)[-1][2] == (directory / "typed-value.txt").read_text(),
                   "Foreground editor lost or changed keystrokes")
        typed = (directory / "typed-value.txt").read_text()
        entries = events(directory)
        first = next(i for i, (_,_,value) in enumerate(entries) if value)
        if not all(active for _,active,_ in entries[first:]) or not typed:
            raise RuntimeError("Foreground focus moved during the configured model turn")
        timeline = [json.loads(line) for line in (directory / "completed-actions.jsonl").read_text().splitlines()]
        names = [n for _,n in timeline]
        index = names.index("window_type")
        if (not names or names[0] != "window_capture" or "window_click" not in names[:index]
                or set(names[:index]) - {"window_capture","window_click"} or names[-1] != "window_capture"
                or "window_set_text" in names or "window_press" not in names[index+1:]
                or not entries[first][0] <= timeline[index][0] <= entries[-1][0]):
            raise RuntimeError(f"The completed tools did not establish a visual edit during human typing: {names}")
        final = target.read_text().rstrip("\n")
        if final != f"{code} / {code}":
            raise RuntimeError(f"Saved file mismatched the fresh random reference: {final!r}")
        for phase in ("before","after"):
            frame = GdkPixbuf.Pixbuf.new_from_file(str(directory / f"agent-{phase}.png"))
            if frame.get_width() > 750 or frame.get_height() > 710 or frame.get_pixels().count(MARKER)>8:
                raise RuntimeError("The scoped capture included the foreground marker or left the target window")
        if not json.loads(out).get("response"):
            raise RuntimeError("The configured model returned no final response")
        time.sleep(1)
        (directory / "end-recording").touch()
        if record.wait(timeout=10):
            raise RuntimeError("The separate private KWin recorder failed")
        caption_video(directory, movie, timeline, verified, live_model=True)
        print(f"PASS: Signed-in Codex read {code} from the first target-only frame, saved {final!r}, and "
              f"confirmed with the final frame. The focused GTK peer received all {len(typed)} typed characters. "
              f"Completed tool sequence {names}.",flush=True)

if __name__ == "__main__":
    if sys.argv[1] == "--host":
        traced_launcher(sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]))
    else:
        run(Path(sys.argv[1]), int(sys.argv[2]))
