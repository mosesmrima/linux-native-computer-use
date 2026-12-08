"""Golden contracts for what ``linux-window`` prints, so agents and skills can rely on the shapes.

Each test drives the real CLI entry point (window_cli.main) through the real client and daemon
socket code, with only the desktop faked: the chooser process, the window gate and the tools.
Fixtures live in tests/unit/fixtures/contracts/. A change that fails here changes the public
contract; update the fixture, SKILL.md and docs together, deliberately.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest

from desktop_control import window_cli
from desktop_control import window_session as ws

FIXTURES = Path(__file__).parent / "fixtures" / "contracts"
SESSION = "0123456789abcdef"
OTHER = "fedcba9876543210"


def golden(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def expected_stdout(value: Any) -> str:
    """One line of compact JSON, non-ASCII kept as is (agents parse it; humans read it)."""
    return json.dumps(value, ensure_ascii=False) + "\n"


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = window_cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def runtime(monkeypatch):
    # Unix socket paths are limited to ~107 bytes, so keep the runtime directory short.
    directory = Path(tempfile.mkdtemp(prefix="lwc-", dir="/tmp"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(directory))
    monkeypatch.delenv(ws.ENV_SESSION, raising=False)
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


# -- fakes -------------------------------------------------------------------------------------

class FakeGate:
    def require_open(self) -> None:
        pass


class FakeTools:
    """Stands in for codex_window.WindowTools; replies like the real tools do (JSON text items)."""

    def __init__(self, failure: Exception | None = None):
        self.failure = failure

    def dispatch(self, name: str, args: dict[str, Any]) -> list[dict[str, str]]:
        if self.failure is not None:
            raise self.failure
        return [{"type": "inputText", "text": json.dumps({"tool": name, **args})}]


def fake_grant(tools: FakeTools | None = None) -> ws.WindowGrant:
    grant = ws.WindowGrant(accessibility="vercel")
    grant.gate = FakeGate()
    grant.tools = tools or FakeTools()
    grant.description = golden("select")
    return grant


def listen(session_id: str) -> socket.socket:
    path = ws.private_runtime_dir() / f"{session_id}.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(4)
    return server


@pytest.fixture
def daemon(runtime):
    """Serve a fake grant with the real daemon loop until the test releases it."""
    pytest.importorskip("gi")
    started = []

    def serve(grant: ws.WindowGrant) -> None:
        listener = listen(grant.description["session_id"])

        def loop() -> None:
            # Like daemon_main: once the grant ends, its socket disappears.
            ws.serve_grant(grant, listener, idle_seconds=30)
            listener.close()
            ws.socket_path(grant.description["session_id"]).unlink(missing_ok=True)

        thread = threading.Thread(target=loop)
        thread.start()
        started.append((thread, listener, grant.description["session_id"]))

    yield serve
    for thread, listener, session_id in started:
        if thread.is_alive():
            try:
                ws.request(session_id, "release", timeout=5)
            except ws.SessionError:
                pass  # The grant already ended on its own (revocation) and is shutting down.
        thread.join(5)
        listener.close()


@pytest.fixture
def chooser(monkeypatch):
    """Replace the detached session process with one that prints a scripted first line."""
    real_popen = subprocess.Popen

    def script(stdout_line: str | None, stderr_text: str = "", status: int = 0) -> None:
        code = (f"import sys; sys.stderr.write({stderr_text!r}); "
                + (f"print({stdout_line!r}, flush=True); " if stdout_line is not None else "")
                + f"sys.exit({status})")

        def popen(_command, **kwargs):
            return real_popen([sys.executable, "-I", "-c", code], **kwargs)

        monkeypatch.setattr(ws.subprocess, "Popen", popen)

    monkeypatch.setattr(ws, "check_desktop_reachable", lambda env=None: None)
    return script


# -- success shapes ----------------------------------------------------------------------------

def test_select_prints_the_session_description(chooser, capsys):
    chooser(json.dumps({"ok": True, "result": golden("select")}))
    assert run(capsys, "select", "--pid", "4242") == (0, expected_stdout(golden("select")), "")


def test_select_keeps_the_fields_the_skill_promises(root):
    skill = (root / "skills/linux-window/SKILL.md").read_text()
    for key in ("session_id", "title", "application"):
        assert f"`{key}`" in skill and key in golden("select")


def test_status_adds_active_to_the_description(daemon, capsys):
    daemon(fake_grant())
    assert run(capsys, "status") == (0, expected_stdout(golden("status")), "")


def test_release_reports_the_released_session(daemon, capsys):
    daemon(fake_grant())
    assert run(capsys, "release") == (0, expected_stdout(golden("release")), "")


@pytest.mark.parametrize("case", ["none", "one", "two"])
def test_sessions_lists_live_sockets(runtime, capsys, case):
    listeners = [listen(session) for session in golden("sessions")[case]["sessions"]]
    try:
        assert run(capsys, "sessions") == (0, expected_stdout(golden("sessions")[case]), "")
    finally:
        for listener in listeners:
            listener.close()


# -- error shapes ------------------------------------------------------------------------------

def check_error(capsys, case: str) -> None:
    spec = golden("errors")[case]
    assert run(capsys, *spec["argv"]) == (1, "", spec["stderr"] + "\n")


def test_select_cancelled(chooser, capsys):
    chooser(json.dumps({"ok": False, "error": "Window selection cancelled"}))
    check_error(capsys, "select_cancelled")


def test_select_daemon_crashed(chooser, capsys):
    chooser(None, "Traceback (most recent call last):\nRuntimeError: no display\n", status=1)
    check_error(capsys, "select_daemon_crashed")


def test_select_bad_numbers(capsys):
    check_error(capsys, "select_bad_numbers")


def test_observe_without_session(runtime, capsys):
    check_error(capsys, "observe_without_session")


def test_observe_with_several_sessions(runtime, capsys):
    listeners = [listen(SESSION), listen(OTHER)]
    try:
        check_error(capsys, "observe_with_several_sessions")
    finally:
        for listener in listeners:
            listener.close()


def test_status_bad_session_id(runtime, capsys):
    check_error(capsys, "status_bad_session_id")


def test_status_after_release(daemon, capsys):
    daemon(fake_grant())
    assert run(capsys, "release")[0] == 0
    check_error(capsys, "status_after_release")


def test_press_stale_handle(daemon, capsys):
    daemon(fake_grant(FakeTools(LookupError("Use a button handle from the latest observation"))))
    check_error(capsys, "press_stale_handle")


def test_press_after_window_closed(daemon, capsys):
    daemon(fake_grant(FakeTools(PermissionError("The approved window closed"))))
    check_error(capsys, "press_after_window_closed")


def test_every_error_fixture_is_exercised():
    tested = {name.removeprefix("test_") for name in globals() if name.startswith("test_")}
    cases = {case for case in golden("errors") if not case.startswith("_")}
    assert cases <= tested, f"error fixtures without a test: {sorted(cases - tested)}"
