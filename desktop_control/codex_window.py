"""Run a Codex turn on an operator-selected accessibility window."""

import base64
import json
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from gi.repository import GLib

from .codex import AppServer, ToolError, function
from .effects import summarize_adapter
from .grant import grant_directory, retained_session, session_lock
from .portal import DesktopPortal, PortalError
from .semantics import AccessibleRef, SemanticWindow, application_for_pid, window_writer
from .vercel_accessibility import VercelWindow, agent_desktop_binary
from .window_access import WindowAccessSession


class WindowTools:
    def __init__(self, scope, monitor=None, visual=None):
        self.visual = visual
        self.scope = scope
        self.monitor = monitor
        self.definitions = [
            function("window_observe", "Read the operator-selected window's accessible controls and current button handles."),
            function("window_press", "Activate an observed button in that exact window without moving foreground focus.",
                     {"button": {"type": "string"}}),
            function("window_set_text", "Replace the full value of an observed editable field. Re-observe after a change.",
                     {"editable": {"type": "string"}, "text": {"type": "string"}}),
        ]
        if visual is not None:
            self.definitions += [
                function("window_capture", "Read pixels of the approved window. Returns an image and its frame token."),
                function("window_click", "Click integer coordinates in the latest approved window image.",
                         {"frame": {"type": "string"}, "x": {"type": "integer"}, "y": {"type": "integer"}}),
                function("window_type", "Insert literal text in the editor selected by the last window click.",
                         {"text": {"type": "string"}}),
            ]
        if monitor is not None:
            self.definitions += [
                function("monitor_capture", "See the separately shared monitor. Its view can include other apps."),
                function("monitor_click", "Click a pixel on the shared monitor using its latest capture.",
                         {"x": {"type": "number"}, "y": {"type": "number"}}),
                function("monitor_key", "Send a key or chord to keyboard focus on the shared desktop.",
                         {"key": {"type": "string"}}),
            ]

        self.arguments = {tool["name"]: set(tool["inputSchema"]["properties"]) for tool in self.definitions}

    def dispatch(self, name, args):
        if name not in self.arguments or not isinstance(args, dict) or set(args) != self.arguments[name]:
            raise ToolError("Unknown tool or invalid arguments for this desktop session")
        try:
            if self.visual and name in {"window_press", "window_set_text"}:
                self.visual.invalidate()
            if name == "window_capture":
                return self.visual.capture()
            if name == "window_click":
                self.visual.click(args["frame"], args["x"], args["y"])
                value = {"accepted": True}
            elif name == "window_type":
                self.visual.type_text(args["text"])
                value = {"accepted": True}
            elif name == "window_observe":
                value = self.scope.observe()
            elif name == "window_press":
                if not isinstance(args["button"], str):
                    raise ToolError("Use a button handle from the latest observation")
                value = _accepted(self.scope.press_button(args["button"]))
            elif name == "window_set_text":
                if not isinstance(args["editable"], str):
                    raise ToolError("Use an editable handle from the latest observation")
                value = _accepted(self.scope.replace_text(args["editable"], args["text"]))
            elif name == "monitor_capture":
                picture, = self.monitor.screenshot()
                data = Path(picture["filepath"]).read_bytes()
                self.monitor.session._require_open()
                return [{"type": "inputImage", "imageUrl": "data:image/jpeg;base64," + base64.b64encode(data).decode()}]
            else:
                self.monitor.dispatch({"monitor_click": "click", "monitor_key": "press_key"}[name], args)
                value = {"sent": True}
        except (LookupError, ValueError, TypeError, GLib.Error, PortalError, OSError, RuntimeError) as error:
            raise ToolError(str(error)) from error
        return [{"type": "inputText", "text": json.dumps(value)}]


def _accepted(reply):
    """The action result, with the adapter's own effect report when it gives one (agent-desktop)."""
    adapter = summarize_adapter(reply)
    return {"accepted": True, "adapter_effect": adapter} if adapter else {"accepted": True}


def run(args, *, on_tool_result=None):
    if args.timeout <= 0:
        raise ValueError("Turn timeout must be positive")
    binary = str(Path(args.codex).resolve()) if os.sep in args.codex else args.codex
    requested = getattr(args, "accessibility", "auto")
    use_vercel = requested == "vercel" or (requested == "auto" and not args.monitor and bool(agent_desktop_binary()))
    if use_vercel and args.monitor:
        raise ValueError("Vercel single-window control requires an exclusive window grant. Remove --monitor.")
    want_visual = getattr(args, "visual", False)
    if want_visual and args.monitor:
        raise ValueError("Single-window visual access requires its own grant. Remove --monitor.")
    if args.window is None:
        from .window_picker import choose_window
        pid, ref = choose_window(args.pid, visual=want_visual)
    else:
        if args.pid is None:
            raise ValueError("Supply the application PID with an explicit window reference")
        pid, ref = args.pid, AccessibleRef(*args.window)
    app = application_for_pid(pid, provider=ref.provider)
    with ExitStack() as resources:
        resources.enter_context(window_writer(ref))
        gate = None if args.monitor else resources.enter_context(WindowAccessSession(app, ref, visual=want_visual))
        window_backend = VercelWindow if use_vercel else SemanticWindow
        scope = window_backend(app, ref, check_authority=gate.require_open if gate else None)
        resources.callback(scope.close)
        directory = Path(resources.enter_context(TemporaryDirectory(prefix="codex-wayland-")))
        workspace = directory / "workspace"
        workspace.mkdir()
        session = monitor = None
        if args.monitor:
            from .sky_server import SkyWaylandServer

            if args.monitor == "restore":
                session, _ = resources.enter_context(retained_session(grant_directory(), prompt_timeout=3, require_saved=True))
            else:
                release = resources.enter_context(session_lock(grant_directory()))
                session = resources.enter_context(DesktopPortal().start())
                session.on_close(release)
            scope.check_authority = session._require_open
            session.on_close(scope.close)
            monitor = SkyWaylandServer(session, directory, resources)
        visual = None
        if want_visual:
            from .visual_window import VisualWindow
            visual = VisualWindow(pid, ref, gate)
            resources.callback(visual.close)
            gate.notify_approved()
            scope.check_authority = visual.require_open
        api = WindowTools(scope, monitor, visual)
        check_session = gate.require_open if gate else session._require_open
        if visual:
            check_session = visual.require_open
        # Always isolate the dedicated engine from ambient plugins, MCP servers and hooks,
        # including monitor turns, whose tools can reach the whole shared desktop.
        codex = resources.enter_context(AppServer(binary, directory, use_user_config=True,
                                                  window_only=True, check_session=check_session))
        def dispatch(name, arguments):
            if gate:
                check_session()
            result = api.dispatch(name, arguments)
            if gate:
                check_session()
            if on_tool_result is not None:
                on_tool_result(name)
            return result

        return codex.run_turn(workspace, args.prompt, api.definitions, dispatch, timeout=args.timeout, desktop_only=True)
