"""Command-line client for the native desktop control prototype."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from gi.repository import GLib

from .portal import CAST, MONITOR, REMOTE, WINDOW, DesktopPortal, PortalError


def probe(_args):
    from .semantics import Atspi

    portal = DesktopPortal()
    return {
        "session_type": os.environ.get("XDG_SESSION_TYPE"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY"),
        "remote_desktop": portal.properties(REMOTE),
        "screen_cast": portal.properties(CAST),
        "accessibility_available": Atspi.get_desktop(0) is not None,
    }


def inspect(args):
    from .semantics import AccessibleRef, SemanticWindow, application_for_pid, snapshot

    if args.window is not None:
        ref = AccessibleRef(*args.window)
        return SemanticWindow(application_for_pid(args.pid, provider=ref.provider), ref).observe()
    return snapshot(application_for_pid(args.pid))


def windows(args):
    from .semantics import AccessibleRef, applications_for_pid, top_level_windows

    listed = []
    for app in applications_for_pid(args.pid):
        for window in top_level_windows(app):
            reference = AccessibleRef.from_node(window)
            listed.append({"name": window.get_name(), "provider": reference.provider, "path": reference.path})
    return listed


def activate(args):
    from .semantics import AccessibleRef, SemanticWindow, application_for_pid

    ref = AccessibleRef(*args.window)
    scope = SemanticWindow(application_for_pid(args.pid, provider=ref.provider), ref)
    buttons = [node["button"] for node in scope.observe() if node["name"] == args.name and "button" in node]
    if len(buttons) != 1:
        raise LookupError(f"Expected one button named {args.name!r} in the selected window, found {len(buttons)}")
    from .semantics import window_writer
    with window_writer(scope.window):
        scope.press_button(buttons[0])
    return {"accepted": True}


def grant(args):
    from .grant import grant_directory, retained_session

    directory = grant_directory()
    with retained_session(
        directory, prompt_timeout=args.prompt_timeout, require_saved=args.verify_only,
    ) as (session, has_previous_grant):
        return {
            "retained_grant_saved": True,
            "previous_token_supplied": has_previous_grant,
            "devices": ["keyboard", "pointer"],
            "monitor_streams": len(session.grant["streams"]),
        }


def capture(args):
    from .capture import capture_png

    source = {"window": WINDOW, "monitor": MONITOR}[args.source]
    with DesktopPortal().start_capture(source_type=source, prompt_timeout=args.prompt_timeout) as session:
        stream = session.require_stream(source_type=source)
        png, dimensions = capture_png(session, stream)
        session._require_open()
        with args.output.open("xb") as output:
            output.write(png)
        return {"source": args.source, "frame_size": dimensions, "frame_path": str(args.output)}


def await_state(app, label, timeout=3):
    from .semantics import snapshot

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(element["name"] == label for element in snapshot(app)):
            return True
        time.sleep(0.075)
    return False


def demo(args):
    from .capture import capture_png
    from .input import send_eis_key
    from .semantics import application_for_pid, activate_button, snapshot

    if args.input == "eis" and not os.access(args.eis_helper, os.X_OK):
        raise PortalError("Build the EIS helper with make or select --input dbus")
    app = application_for_pid(args.pid)
    available = snapshot(app)
    required = {"Desktop Control Test Fixture", "Semantic test", "Key event pending"}
    if not required.issubset({node["name"] for node in available}):
        raise PortalError("The selected process does not expose the expected fresh test fixture")
    portal = DesktopPortal()
    with portal.start(devices=1, sources=WINDOW, prompt_timeout=args.prompt_timeout) as session:
        stream = session.require_stream(source_type=WINDOW)
        _, stream_metadata = stream
        if not session.grant.get("devices", 0) & 1:
            raise PortalError("The portal did not grant keyboard input")
        activate_button(app, "Semantic test")
        if not await_state(app, "Semantic action observed"):
            raise RuntimeError("Fixture did not confirm the semantic action")
        # Window capture and keyboard focus are separate capabilities.
        print("Focus Desktop Control Test Fixture to finish the keyboard test.", file=sys.stderr, flush=True)
        if not await_state(app, "Fixture active", timeout=25):
            raise RuntimeError("Test fixture is not focused; no keyboard input was sent")
        if args.input == "eis":
            fd = session.connect_eis()
            try:
                send_eis_key(args.eis_helper, fd, 66)  # Linux evdev KEY_F8
            finally:
                os.close(fd)
        else:
            session.notify_input("NotifyKeyboardKeysym", "(oa{sv}iu)", 0xFFC5, 1)
            session.notify_input("NotifyKeyboardKeysym", "(oa{sv}iu)", 0xFFC5, 0)
        if not await_state(app, "F8 key event observed"):
            raise RuntimeError("Fixture did not receive F8; check keyboard focus")
        png, dimensions = capture_png(session, stream)
        with args.output.open("xb") as output:
            output.write(png)
        return {
            "semantic_action_observed": True,
            "key_event_observed": True,
            "input_transport": args.input,
            "stream_source_type": stream_metadata["source_type"],
            "stream_logical_size": stream_metadata.get("logical_size", stream_metadata.get("size")),
            "frame_size": dimensions,
            "frame_path": str(args.output),
        }


def main():
    from . import __version__

    parser = argparse.ArgumentParser(prog="python3 -m desktop_control", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="Read portal and accessibility capabilities").set_defaults(run=probe)
    inspect_parser = commands.add_parser("inspect", help="Read the AT-SPI tree for one process")
    inspect_parser.add_argument("pid", type=int)
    inspect_parser.add_argument("--window", nargs=2, metavar=("PROVIDER", "PATH"), help="Read an exact window")
    inspect_parser.set_defaults(run=inspect)
    windows_parser = commands.add_parser("windows", help="List the accessible windows for one process")
    windows_parser.add_argument("pid", type=int)
    windows_parser.set_defaults(run=windows)
    activate_parser = commands.add_parser("activate", help="Invoke an accessible button in an exact window")
    activate_parser.add_argument("pid", type=int)
    activate_parser.add_argument("--window", nargs=2, metavar=("PROVIDER", "PATH"), required=True)
    activate_parser.add_argument("--name", required=True, help="The unique button name within the selected window")
    activate_parser.set_defaults(run=activate)
    def run_codex_window(args):
        from .codex_window import run

        return run(args)

    runner = commands.add_parser("codex-window", help="Run a Codex turn on one exact accessible window")
    runner.add_argument("pid", type=int, nargs="?", help="Limit selection to this application")
    runner.add_argument("--window", nargs=2, metavar=("PROVIDER", "PATH"))
    runner.add_argument("--prompt", required=True, help="Task to send to the configured Codex model")
    runner.add_argument("--visual", action="store_true", help="Request private pixels and input from a bridge-enabled Qt window")
    runner.add_argument("--accessibility", choices=("auto", "vercel", "atspi"), default="auto",
                        help="Use Vercel agent-desktop when installed for single-window turns, or choose a backend")
    runner.add_argument("--monitor", choices=("ask", "restore"), help="Also grant the shared monitor and foreground seat")
    bundled = Path("/usr/lib/chatgpt/resources/codex")
    runner.add_argument("--codex", default=str(bundled) if bundled.is_file() else "codex", help="Codex executable on PATH or an absolute path")
    runner.add_argument("--timeout", type=int, default=180, help="Maximum model turn duration in seconds")
    runner.set_defaults(run=run_codex_window)
    def stop_window(args):
        from .window_access import stop_window as stop

        return stop(args.session_id)

    stopper = commands.add_parser("stop-window", help="Revoke an active Codex window session")
    stopper.add_argument("session_id", nargs="?", help="Required when multiple sessions are active")
    stopper.set_defaults(run=stop_window)
    doctor_parser = commands.add_parser("doctor", help="Check this desktop's prerequisites (read-only)")
    doctor_parser.add_argument("--json", action="store_true", help="Print machine-readable results")
    doctor_parser.set_defaults(run=None)
    mcp_parser = commands.add_parser("mcp", help="Serve window-scoped tools to an MCP client over stdio")
    mcp_parser.add_argument("--accessibility", choices=("auto", "vercel", "atspi"), default="auto",
                            help="Use Vercel agent-desktop when installed, or choose a backend")
    mcp_parser.set_defaults(run=None)
    grant_parser = commands.add_parser("grant", help="Request or verify a retained monitor and input grant")
    grant_parser.add_argument("--verify-only", action="store_true", help="Require an existing token")
    grant_parser.add_argument("--prompt-timeout", type=int, choices=range(1, 301), default=120, metavar="SECONDS")
    grant_parser.set_defaults(run=grant)
    capture_parser = commands.add_parser("capture", help="Capture one desktop-approved window or monitor")
    capture_parser.add_argument("--source", choices=("window", "monitor"), default="window")
    capture_parser.add_argument("--output", type=Path, required=True, help="New file to write the consented frame to")
    capture_parser.add_argument("--prompt-timeout", type=int, choices=range(1, 301), default=120, metavar="SECONDS")
    capture_parser.set_defaults(run=capture)
    demo_parser = commands.add_parser("demo", help="Test consent, capture, and input with the GTK fixture")
    demo_parser.add_argument("pid", type=int)
    demo_parser.add_argument("--output", type=Path, required=True, help="New file to write the consented frame to")
    demo_parser.add_argument("--input", choices=("eis", "dbus"), default="eis")
    demo_parser.add_argument("--eis-helper", type=Path, default=Path("build/desktop-control-eis-key"))
    demo_parser.add_argument("--prompt-timeout", type=int, choices=range(1, 301), default=120, metavar="SECONDS")
    demo_parser.set_defaults(run=demo)
    args = parser.parse_args()
    if args.command == "doctor":
        from .doctor import main as doctor

        sys.exit(doctor(["--json"] if args.json else []))
    if args.command == "mcp":
        from .mcp_server import serve

        sys.exit(serve(accessibility=args.accessibility))
    try:
        print(json.dumps(args.run(args), indent=2))
    except (GLib.Error, LookupError, OSError, ValueError, PortalError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
