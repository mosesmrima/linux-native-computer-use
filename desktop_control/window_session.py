"""A persistent, operator-approved window grant that any agent harness drives from its shell.

``select`` opens the native chooser. After the person at the desktop picks a window, a small
background process keeps that one grant open and answers later commands (the operations registered
in ``window_ops``, plus ``status`` and ``release``) over a private Unix socket. The agent's own model does the
reasoning; this process only enforces scope and revocation.

Access ends with ``release``, ``stop``, the desktop notification's or tray indicator's Stop action,
the window closing, or after an idle timeout.
"""

from __future__ import annotations

import json
import os
import re
import selectors
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

SESSION_ID = re.compile(r"[a-f0-9]{16}")
ENV_SESSION = "LINUX_WINDOW_SESSION"
DEFAULT_IDLE_MINUTES = 30
REQUEST_LIMIT = 1 << 20
POLL_SECONDS = 0.05
RECEIVE_SECONDS = 5
CHOOSER_SECONDS = 600


class SessionError(Exception):
    """A failure the agent can read and act on."""


# -- runtime directory -------------------------------------------------------------------------

def runtime_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    return base / "native-linux-computer-use"


def private_runtime_dir(env: dict[str, str] | None = None) -> Path:
    """Create (or check) the per-user socket directory: owned by us, not a symlink, mode 0700."""
    directory = runtime_dir(env)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid():
        raise SessionError(f"Refusing to use {directory}: it must be a directory owned by this user")
    if info.st_mode & 0o077:
        directory.chmod(0o700)
    return directory


def socket_path(session_id: str, env: dict[str, str] | None = None) -> Path:
    if not SESSION_ID.fullmatch(session_id):
        raise SessionError("Session IDs are 16 lowercase hexadecimal characters")
    return runtime_dir(env) / f"{session_id}.sock"


# -- client ----------------------------------------------------------------------------------

def request(session_id: str, operation: str, arguments: dict[str, Any] | None = None, *,
            timeout: float = 60, env: dict[str, str] | None = None) -> Any:
    path = socket_path(session_id, env)
    message = json.dumps({"op": operation, "args": arguments or {}}, ensure_ascii=False).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(path))
            client.sendall(message)
            client.shutdown(socket.SHUT_WR)
            data = _read_all(client)
    except FileNotFoundError as error:
        raise SessionError(f"Window session {session_id} is not active. Run: select") from error
    except ConnectionRefusedError as error:
        path.unlink(missing_ok=True)  # A crashed session left its socket behind.
        raise SessionError(f"Window session {session_id} ended. Run: select") from error
    except TimeoutError as error:
        raise SessionError("The window session did not answer in time") from error
    reply = json.loads(data or b"{}")
    if not reply.get("ok"):
        raise SessionError(reply.get("error") or "The window session refused the request")
    return reply.get("result")


def _read_all(connection: socket.socket) -> bytes:
    data = bytearray()
    while chunk := connection.recv(65536):
        data.extend(chunk)
        if len(data) > REQUEST_LIMIT * 16:
            raise SessionError("The window session sent an oversized reply")
    return bytes(data)


def active_sessions(env: dict[str, str] | None = None) -> list[str]:
    directory = runtime_dir(env)
    if not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob("*.sock")):
        session_id = path.stem
        if not SESSION_ID.fullmatch(session_id):
            continue
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.connect(str(path))
            except OSError:
                path.unlink(missing_ok=True)
                continue
        found.append(session_id)
    return found


def resolve_session(explicit: str | None = None, env: dict[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    chosen = explicit or env.get(ENV_SESSION)
    if chosen:
        return chosen
    sessions = active_sessions(env)
    if len(sessions) == 1:
        return sessions[0]
    if not sessions:
        raise SessionError("No window is selected. Run: select (the operator picks the window)")
    raise SessionError("Several window sessions are active; pass --session ID or set "
                       f"{ENV_SESSION}. Active: {', '.join(sessions)}")


SANDBOX_HINT = ("Cannot reach the desktop session bus; an agent sandbox is probably blocking it. Run linux-window "
                "outside the sandbox (for Codex: linux-native-computer-use skills install --codex-rule).")


def session_bus_path(env: dict[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    for part in env.get("DBUS_SESSION_BUS_ADDRESS", "").split(";"):
        if part.startswith("unix:"):
            options = dict(item.split("=", 1) for item in part[5:].split(",") if "=" in item)
            if "path" in options:
                return options["path"]
            if "abstract" in options:
                return "\0" + options["abstract"]
    runtime = env.get("XDG_RUNTIME_DIR")
    return f"{runtime}/bus" if runtime else None


def check_desktop_reachable(env: dict[str, str] | None = None) -> None:
    """Fail with a clear message when a sandbox blocks the desktop instead of letting AT-SPI abort."""
    env = os.environ if env is None else env
    if not (env.get("WAYLAND_DISPLAY") or env.get("DISPLAY")):
        raise SessionError("No graphical session in this environment (DISPLAY/WAYLAND_DISPLAY unset)")
    path = session_bus_path(env)
    if path is None:
        raise SessionError("No desktop session bus (DBUS_SESSION_BUS_ADDRESS unset)")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(2)
        try:
            probe.connect(path)
        except PermissionError as error:
            raise SessionError(SANDBOX_HINT) from error
        except OSError as error:
            raise SessionError(f"Cannot reach the desktop session bus: {error}") from error


def start(pid: int | None = None, *, accessibility: str = "vercel", idle_minutes: float = DEFAULT_IDLE_MINUTES,
          timeout: float = 600, verify: bool = True, app: str | None = None,
          always_choose: bool = False) -> dict[str, Any]:
    """Launch a detached session process, wait for the operator's choice and return its description."""
    root = str(Path(__file__).resolve().parents[1])
    bootstrap = ("import sys; sys.path.insert(0, sys.argv[1]); "
                 "from desktop_control.window_session import daemon_main; daemon_main(sys.argv[2:])")
    command = [sys.executable, "-I", "-c", bootstrap, root, "--accessibility", accessibility,
               "--idle-minutes", str(idle_minutes)]
    if pid is not None:
        command += ["--pid", str(pid)]
    if not verify:
        command.append("--no-verify")
    if app is not None:
        command += ["--app", app]
    if always_choose:
        command.append("--always-choose")  # ignore remembered apps: the operator picks the window
    check_desktop_reachable()
    # A new session and no inherited stdio: the agent's shell call returns as soon as we do.
    # Startup diagnostics go to an unlinked temporary file the daemon replaces once it is ready.
    with tempfile.TemporaryFile("w+") as diagnostics:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=diagnostics, start_new_session=True, text=True)
        try:
            line = _readline_with_timeout(process, timeout)
        except BaseException:
            process.kill()
            raise
        finally:
            process.stdout.close()
        try:
            reply = json.loads(line)
        except ValueError:
            _reap(process)
            diagnostics.seek(0)
            detail = [text for text in diagnostics.read().splitlines() if text.strip()]
            raise SessionError("The window session failed to start" + (f": {detail[-1].strip()}" if detail else "")) from None
    if not reply.get("ok"):
        _reap(process)
        raise SessionError(reply.get("error") or "No window was selected")
    return reply["result"]


def _reap(process: subprocess.Popen) -> None:
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _readline_with_timeout(process: subprocess.Popen, timeout: float) -> str:
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(timeout):
            raise SessionError("Timed out waiting for the operator to choose a window")
    return process.stdout.readline()


# -- server ----------------------------------------------------------------------------------

class WindowGrant:
    """One approved window and the scoped accessibility tools for it."""

    def __init__(self, *, accessibility: str = "vercel", verify: bool = True):
        from .effects import Verifier

        self.accessibility = accessibility
        self.verify = verify  # check the effect of every mutating operation (select --no-verify turns it off)
        self.verifier = Verifier()
        self.resources = ExitStack()
        self.gate = None
        self.tools = None
        self.description: dict[str, Any] = {}

    def select(self, pid: int | None, app: str | None = None, *, always_choose: bool = False) -> dict[str, Any]:
        from .codex_window import WindowTools
        from .semantics import SemanticWindow, application_for_pid, window_writer
        from .status_indicator import attach_indicator
        from .vercel_accessibility import VercelWindow, agent_desktop_binary
        from .remembered_select import pick_window
        from .window_access import WindowAccessSession

        # The daemon bounds the chooser itself, in case the agent that asked has gone away.
        pick = pick_window(pid, app, timeout=CHOOSER_SECONDS, use_remembered=not always_choose)
        owner, ref = pick.owner, pick.ref
        use_vercel = self.accessibility == "vercel" or (self.accessibility == "auto" and bool(agent_desktop_binary()))
        app = application_for_pid(owner, provider=ref.provider)
        self.resources.enter_context(window_writer(ref))
        self.gate = self.resources.enter_context(WindowAccessSession(app, ref))
        backend = VercelWindow if use_vercel else SemanticWindow
        scope = backend(app, ref, check_authority=self.gate.require_open)
        self.resources.callback(scope.close)
        self.tools = WindowTools(scope)
        self.description = {
            "session_id": self.gate.id, "title": self.gate._live_root().get_name() or "Untitled window",
            "application": app.get_name() or "Application", "pid": owner,
            "adapter": "vercel" if use_vercel else "atspi", "verify": self.verify,
            "chooser": pick.remembered_app is None,
            **{key: value for key, value in (("remembered_app", pick.remembered_app), ("stored_app", pick.stored_app),
                                             ("remember_error", pick.remember_error)) if value},
        }
        # A tray indicator while the grant lasts; the notification sent above stays in every case.
        tray = attach_indicator(self.resources, self.gate.bus, self.description, self.gate.revoke)
        self.description["tray_indicator"] = tray
        return self.description

    def require_open(self) -> None:
        self.gate.require_open()

    def handle(self, operation: str, args: dict[str, Any]) -> Any:
        if operation == "status":
            return {**self.description, "active": True}
        from .window_ops import OperationError, get, validate

        try:
            spec = get(operation)
            values = validate(spec, args)
        except OperationError as error:
            raise SessionError(str(error)) from error
        self.require_open()
        if not (spec.mutating and self.verify):
            result = spec.run(self, values)
            self.require_open()
            # The adapter's raw effect is only for the verifier; never hand internal keys to the agent.
            return {k: v for k, v in result.items() if k != "adapter_effect"} if isinstance(result, dict) else result
        # Witness the window before and after, so the agent learns whether the action took effect.
        probe = self.verifier.before(getattr(self.tools, "scope", None), spec.name, values)
        result = spec.run(self, values)
        self.require_open()
        result = self.verifier.attach(probe, result)
        self.require_open()
        return result

    def close(self) -> None:
        self.resources.close()


def _peer_is_us(connection: socket.socket) -> bool:
    credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    _pid, uid, _gid = (int.from_bytes(credentials[i:i + 4], sys.byteorder) for i in (0, 4, 8))
    return uid == os.getuid()


def _receive(connection: socket.socket, deadline_seconds: float = RECEIVE_SECONDS) -> dict[str, Any]:
    """Read one newline-terminated request within a total deadline, so slow clients cannot stall us."""
    deadline = time.monotonic() + deadline_seconds
    data = bytearray()
    while b"\n" not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SessionError("Request timed out")
        connection.settimeout(remaining)
        try:
            chunk = connection.recv(65536)
        except TimeoutError as error:
            raise SessionError("Request timed out") from error
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > REQUEST_LIMIT:
            raise SessionError("Request too large")
    message = json.loads(data.split(b"\n", 1)[0])
    if not isinstance(message, dict) or not isinstance(message.get("args", {}), dict):
        raise SessionError("Malformed request")
    return message


def serve_grant(grant: WindowGrant, listener: socket.socket, *, idle_seconds: float,
                clock=time.monotonic) -> str:
    """Answer requests until release, revocation or idle timeout. Returns the reason it stopped."""
    from gi.repository import GLib

    listener.setblocking(False)
    last_used = clock()
    with selectors.DefaultSelector() as selector:
        selector.register(listener, selectors.EVENT_READ)
        while True:
            try:
                grant.require_open()
            except (PermissionError, OSError, RuntimeError, GLib.Error):
                return "revoked"
            if clock() - last_used > idle_seconds:
                return "idle"
            if not selector.select(POLL_SECONDS):
                continue
            connection, _ = listener.accept()
            with connection:
                connection.setblocking(True)
                stop, used = _answer(grant, connection)
            if used:
                last_used = clock()  # Only real, authorized operations keep the grant alive.
            if stop:
                return stop


def _answer(grant: WindowGrant, connection: socket.socket) -> tuple[str | None, bool]:
    """Serve one request. Returns (reason to stop or None, whether it was a real operation)."""
    from gi.repository import GLib

    from .codex import ToolError

    stop, used = None, False
    try:
        if not _peer_is_us(connection):
            return None, False
        message = _receive(connection)
        operation = message.get("op")
        if operation == "release":
            reply, stop = {"ok": True, "result": {"released": grant.description.get("session_id")}}, "released"
        else:
            reply = {"ok": True, "result": grant.handle(operation, message.get("args") or {})}
            used = operation != "status"  # handle() raised for anything unregistered
    except PermissionError as error:
        reply, stop = {"ok": False, "error": f"Window access ended: {error}. Run select again."}, "revoked"
    except GLib.Error as error:
        # An unresponsive application: report it but keep the grant; revocation is checked separately.
        reply = {"ok": False, "error": f"The application did not complete the request: {error.message}"}
    except (SessionError, ToolError, LookupError, ValueError, TypeError, RuntimeError, OSError) as error:
        reply = {"ok": False, "error": str(error)}
    except Exception as error:  # noqa: BLE001 - a bug in one operation must not end the operator's grant
        import traceback

        traceback.print_exc(file=sys.stderr)  # the session log, private to this user
        reply = {"ok": False, "error": f"Internal error in {type(error).__name__}; the window stays approved. "
                                       "Details are in the session log."}
    try:
        connection.sendall(json.dumps(reply, ensure_ascii=False).encode())
    except OSError:
        pass  # The client gave up; the grant itself is unaffected.
    return stop, used


def _report(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)


def _exit_cleanly_on_signals() -> None:
    """Turn SIGTERM/SIGHUP into SystemExit so the finally blocks remove the socket, log and screenshots."""
    import signal

    def leave(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, leave)


def daemon_main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="window-session")
    parser.add_argument("--pid", type=int)
    parser.add_argument("--app")
    parser.add_argument("--accessibility", choices=("auto", "vercel", "atspi"), default="vercel")
    parser.add_argument("--idle-minutes", type=float, default=DEFAULT_IDLE_MINUTES)
    parser.add_argument("--no-verify", dest="verify", action="store_false")
    parser.add_argument("--always-choose", action="store_true")
    args = parser.parse_args(argv)
    _exit_cleanly_on_signals()
    grant = WindowGrant(accessibility=args.accessibility, verify=args.verify)
    path = None
    try:
        try:
            directory = private_runtime_dir()
            description = grant.select(args.pid, args.app, always_choose=args.always_choose)
            path = socket_path(description["session_id"])
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            old_umask = os.umask(0o177)
            try:
                listener.bind(str(path))
            finally:
                os.umask(old_umask)
            listener.listen(8)
            log = os.open(directory / f"{description['session_id']}.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.dup2(log, 2)
            os.close(log)
        except Exception as error:  # noqa: BLE001 - every failure must reach the waiting client
            _report({"ok": False, "error": str(error) or type(error).__name__})
            return
        _report({"ok": True, "result": description})
        with listener:
            reason = serve_grant(grant, listener, idle_seconds=args.idle_minutes * 60)
        print(f"Window session ended: {reason}", file=sys.stderr, flush=True)
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
            path.with_suffix(".log").unlink(missing_ok=True)
        grant.close()
