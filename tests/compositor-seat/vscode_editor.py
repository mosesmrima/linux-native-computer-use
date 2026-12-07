"""Open an isolated released VS Code profile and observe its ordinary native toplevel."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

DEFAULT_TITLE = "Venue notes in Visual Studio Code"
EXPECTED = "Venue notes\n\nvenue confirmed for friday"
PROMPT = ("The approved Visual Studio Code window has venue.txt open. Leave the heading 'Venue notes' "
          "and the blank second line intact. Click in the text editor below the heading at the end of "
          "the document on blank line 3. After an accepted click, use window_type to enter exactly "
          "'venue confirmed for friday'. The user's other window keeps foreground focus by design. "
          "The editor autosaves. Use a fresh capture to verify the text. Do not type extra spaces or a newline.")


def open_document(stack, directory, window_title=DEFAULT_TITLE):
    binary = Path(os.environ["COMPOSITOR_VSCODE_BIN"]).resolve(strict=True)
    if not os.access(binary, os.X_OK):
        raise FileNotFoundError(binary)
    profile = directory / "code-profile"
    settings = profile / "User" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({
        "files.autoSave": "afterDelay", "files.autoSaveDelay": 350,
        "files.insertFinalNewline": False, "window.title": window_title,
        "workbench.startupEditor": "none", "workbench.secondarySideBar.defaultVisibility": "hidden",
        "workbench.reduceMotion": "on", "telemetry.telemetryLevel": "off", "update.mode": "none",
        "editor.minimap.enabled": False, "editor.fontSize": 19, "editor.wordWrap": "on", "editor.cursorBlinking": "solid",
        "security.workspace.trust.enabled": False,
    }))
    workspace = directory / "vscode-workspace"
    workspace.mkdir()
    document = workspace / "venue.txt"
    document.write_text("Venue notes\n\n")
    trace = directory / "vscode.log"
    # This private profile contains only synthetic data. Selecting Chromium's
    # basic store avoids asking for a new GNOME keyring in the disposable login.
    editor = subprocess.Popen([str(binary), "--password-store=basic", "--ozone-platform=wayland", "--disable-gpu",
                              "--skip-welcome", "--disable-extensions",
                            "--disable-workspace-trust", "--new-window", "--user-data-dir", str(profile),
                            "--extensions-dir", str(directory / "extensions"), str(document)],
                    env={**os.environ, "WAYLAND_DEBUG": "client"},
                    stdout=stack.enter_context(trace.open("w")), stderr=subprocess.STDOUT)
    def stop_editor():
        if editor.poll() is None:
            editor.terminate()
            try:
                editor.wait(timeout=5)
            except subprocess.TimeoutExpired:
                editor.kill()
                editor.wait(timeout=5)
    stack.callback(stop_editor)
    deadline = time.monotonic() + 60
    pattern = re.compile(r'xdg_toplevel(?:[@#]\d+)?\.set_title\("(' + re.escape(window_title) + r')"\)')
    with trace.open() as events:
        while editor.poll() is None:
            for line in events:
                match = pattern.search(line)
                if match:
                    return editor, document, match.group(1)
            if time.monotonic() >= deadline:
                raise TimeoutError("The released editor did not expose the open venue.txt window")
            time.sleep(.2)
    raise RuntimeError(f"The released editor exited before opening its document ({editor.returncode})")


def check_saved(directory):
    document = directory / "vscode-workspace" / "venue.txt"
    deadline = time.monotonic() + 3
    while document.read_text() != EXPECTED:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"The released VS Code editor saved unexpected bytes: {document.read_text()!r}")
        time.sleep(.1)
    start, finish = [int((directory / f"peer-{boundary}").read_text()) for boundary in ("start", "finish")]
    saved = document.stat().st_mtime_ns // 1_000_000
    if not start <= saved <= finish:
        raise RuntimeError("The real file was saved outside the foreground typing interval")


def hold(directory):
    def terminate(_signum, _stack):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    with ExitStack() as stack:
        # A short visible name fits the fixed-size KWin test chooser.
        editor, _, _ = open_document(stack, directory, window_title="Venue")
        (directory / "vscode-ready").touch()
        editor.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--prompt"]:
        print(PROMPT)
    elif len(sys.argv) == 3 and sys.argv[1] == "--verify":
        check_saved(Path(sys.argv[2]))
    else:
        hold(Path(sys.argv[1]))
