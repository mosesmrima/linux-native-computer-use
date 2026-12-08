import json
import shutil
import socket
import tempfile
import threading
from pathlib import Path

import pytest

from desktop_control import window_session as ws
from desktop_control.window_session import SessionError


@pytest.fixture
def env():
    # Unix socket paths are limited to ~107 bytes, so keep the runtime directory short.
    runtime = Path(tempfile.mkdtemp(prefix="lw-", dir="/tmp"))
    yield {"XDG_RUNTIME_DIR": str(runtime)}
    shutil.rmtree(runtime, ignore_errors=True)


def test_runtime_dir_is_private(env, tmp_path):
    directory = ws.private_runtime_dir(env)
    assert directory.stat().st_mode & 0o777 == 0o700
    directory.chmod(0o755)
    assert ws.private_runtime_dir(env).stat().st_mode & 0o777 == 0o700


def test_runtime_dir_rejects_symlink(env, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (Path(env["XDG_RUNTIME_DIR"]) / "native-linux-computer-use").symlink_to(target)
    with pytest.raises(SessionError):
        ws.private_runtime_dir(env)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ABCDEF0123456789", "short"])
def test_socket_path_rejects_bad_ids(env, bad):
    with pytest.raises(SessionError):
        ws.socket_path(bad, env)


def test_resolve_session(env):
    assert ws.resolve_session("a" * 16, env) == "a" * 16
    assert ws.resolve_session(None, {**env, ws.ENV_SESSION: "b" * 16}) == "b" * 16
    with pytest.raises(SessionError, match="No window is selected"):
        ws.resolve_session(None, env)


def listen(env, session_id):
    directory = ws.private_runtime_dir(env)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(directory / f"{session_id}.sock"))
    server.listen(4)
    return server


def test_active_sessions_prunes_stale_sockets(env):
    live = listen(env, "a" * 16)
    stale = listen(env, "b" * 16)
    stale.close()
    try:
        assert ws.active_sessions(env) == ["a" * 16]
        assert not (ws.runtime_dir(env) / f"{'b' * 16}.sock").exists()
        second = listen(env, "c" * 16)
        with pytest.raises(SessionError, match="Several"):
            ws.resolve_session(None, env)
        second.close()
    finally:
        live.close()


class FakeGrant:
    def __init__(self):
        self.description = {"session_id": "d" * 16, "title": "Calc"}
        self.open = True
        self.requests = []

    def require_open(self):
        if not self.open:
            raise PermissionError("revoked")

    def handle(self, operation, args):
        self.requests.append((operation, args))
        if operation == "press" and args.get("button") == "bad":
            raise LookupError("Use a button handle from the latest observation")
        return {"accepted": True}


def serve_in_thread(env, grant, **kwargs):
    pytest.importorskip("gi")
    listener = listen(env, grant.description["session_id"])
    result = {}
    thread = threading.Thread(target=lambda: result.update(reason=ws.serve_grant(grant, listener, **kwargs)))
    thread.start()
    return thread, result, listener


def test_round_trip_and_release(env):
    grant = FakeGrant()
    thread, result, listener = serve_in_thread(env, grant, idle_seconds=30)
    session = grant.description["session_id"]
    try:
        assert ws.request(session, "press", {"button": "ok"}, env=env) == {"accepted": True}
        with pytest.raises(SessionError, match="latest observation"):
            ws.request(session, "press", {"button": "bad"}, env=env)
        assert ws.request(session, "release", env=env) == {"released": session}
        thread.join(5)
    finally:
        listener.close()
    assert result["reason"] == "released"
    assert grant.requests == [("press", {"button": "ok"}), ("press", {"button": "bad"})]


def test_revocation_and_idle_end_the_session(env):
    grant = FakeGrant()
    grant.open = False
    thread, result, listener = serve_in_thread(env, grant, idle_seconds=30)
    thread.join(5)
    listener.close()
    assert result["reason"] == "revoked"

    grant = FakeGrant()
    grant.description["session_id"] = "e" * 16
    thread, result, listener = serve_in_thread(env, grant, idle_seconds=0.1)
    thread.join(5)
    listener.close()
    assert result["reason"] == "idle"


def test_request_to_missing_session(env):
    with pytest.raises(SessionError, match="not active"):
        ws.request("f" * 16, "observe", env=env)


def test_grant_handle_validates_arguments():
    grant = ws.WindowGrant()
    grant.description = {"session_id": "a" * 16}
    assert grant.handle("status", {})["active"] is True
    with pytest.raises(SessionError, match="Unknown operation"):
        grant.handle("delete_everything", {})
    with pytest.raises(SessionError, match="button must be str"):
        grant.handle("press", {"button": 5})


def test_peer_credentials_accept_same_user():
    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        assert ws._peer_is_us(left)


def test_session_bus_path_parsing():
    assert ws.session_bus_path({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus,guid=x"}) == "/run/user/1/bus"
    assert ws.session_bus_path({"DBUS_SESSION_BUS_ADDRESS": "unix:abstract=/tmp/dbus-1"}) == "\0/tmp/dbus-1"
    assert ws.session_bus_path({"XDG_RUNTIME_DIR": "/run/user/2"}) == "/run/user/2/bus"
    assert ws.session_bus_path({}) is None


def test_check_desktop_reachable(env):
    with pytest.raises(SessionError, match="No graphical session"):
        ws.check_desktop_reachable({})
    with pytest.raises(SessionError, match="Cannot reach"):
        ws.check_desktop_reachable({"DISPLAY": ":0", "DBUS_SESSION_BUS_ADDRESS": f"unix:path={env['XDG_RUNTIME_DIR']}/x"})
    bus = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bus.bind(f"{env['XDG_RUNTIME_DIR']}/bus")
    bus.listen(1)
    with bus:
        ws.check_desktop_reachable({"DISPLAY": ":0", "XDG_RUNTIME_DIR": env["XDG_RUNTIME_DIR"]})


def test_receive_enforces_a_total_deadline():
    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        right.sendall(b'{"op": "obs')  # never finishes the line
        with pytest.raises(SessionError, match="timed out"):
            ws._receive(left, deadline_seconds=0.3)


def test_receive_reads_one_line_without_waiting_for_eof():
    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        right.sendall(b'{"op": "status", "args": {}}\n')
        assert ws._receive(left, deadline_seconds=1) == {"op": "status", "args": {}}


def test_empty_connections_do_not_keep_a_session_alive(env):
    grant = FakeGrant()
    grant.description["session_id"] = "9" * 16
    thread, result, listener = serve_in_thread(env, grant, idle_seconds=0.6)
    path = ws.socket_path("9" * 16, env)
    import time

    end = time.monotonic() + 3
    while thread.is_alive() and time.monotonic() < end:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.connect(str(path))
            except OSError:
                break
        time.sleep(0.1)
    thread.join(3)
    listener.close()
    assert result.get("reason") == "idle"


class RecordingVerifier:
    def __init__(self):
        self.calls = []

    def before(self, scope, operation, args):
        self.calls.append(("before", operation))
        return "probe"

    def attach(self, probe, result):
        self.calls.append(("attach", probe))
        return {**result, "effect": {"verified": True}}


class ScriptedTools:
    scope = "scope"

    def dispatch(self, name, args):
        import json
        value = [] if name == "window_observe" else {"accepted": True}
        return [{"type": "inputText", "text": json.dumps(value)}]


def scripted_grant(verify=True):
    grant = ws.WindowGrant(verify=verify)
    grant.description = {"session_id": "a" * 16, "verify": verify}
    grant.tools = ScriptedTools()
    grant.require_open = lambda: None
    grant.verifier = RecordingVerifier()
    return grant


def test_mutating_operations_report_their_effect():
    grant = scripted_grant()
    assert grant.handle("press", {"button": "h"}) == {"accepted": True, "effect": {"verified": True}}
    assert grant.verifier.calls == [("before", "press"), ("attach", "probe")]


def test_read_only_operations_are_not_verified():
    grant = scripted_grant()
    assert grant.handle("observe", {}) == []
    assert grant.verifier.calls == []


def test_no_verify_session_skips_effect_checks():
    grant = scripted_grant(verify=False)
    assert grant.handle("set_text", {"editable": "e", "text": "x"}) == {"accepted": True}
    assert grant.verifier.calls == []
    assert grant.handle("status", {})["verify"] is False


def test_start_passes_no_verify_to_the_daemon(monkeypatch):
    seen = {}

    class Stop(Exception):
        pass

    def popen(command, **_kwargs):
        seen["command"] = command
        raise Stop

    monkeypatch.setattr(ws, "check_desktop_reachable", lambda: None)
    monkeypatch.setattr(ws.subprocess, "Popen", popen)
    with pytest.raises(Stop):
        ws.start(verify=False)
    assert "--no-verify" in seen["command"]
    with pytest.raises(Stop):
        ws.start()
    assert "--no-verify" not in seen["command"]


def test_unexpected_error_in_an_operation_keeps_the_grant(capsys):
    class Buggy(FakeGrant):
        def handle(self, operation, args):
            raise AttributeError("bug")

    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        right.sendall(b'{"op": "observe"}\n')
        stop, used = ws._answer(Buggy(), left)
        reply = json.loads(right.recv(65536))
    assert stop is None and used is False  # a failed operation does not extend the idle timer
    assert reply["ok"] is False and "window stays approved" in reply["error"] and "bug" not in reply["error"]
    assert "AttributeError" in capsys.readouterr().err  # full detail goes to the private session log


def test_no_verify_results_hide_the_adapters_internal_effect():
    from desktop_control import window_ops

    spec = window_ops.Operation("demo_mutate", "demo", lambda grant, args: {"accepted": True, "adapter_effect": {"x": 1}},
                                mutating=True)
    grant = ws.WindowGrant(verify=False)
    grant.gate = type("Gate", (), {"require_open": lambda self: None})()
    original = window_ops.get
    try:
        window_ops.get = lambda name: spec if name == "demo_mutate" else original(name)
        assert grant.handle("demo_mutate", {}) == {"accepted": True}
    finally:
        window_ops.get = original
