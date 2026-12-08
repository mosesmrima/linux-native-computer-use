import io
import json

import pytest

from desktop_control import window_cli
from desktop_control.window_session import SessionError


def parse(*argv):
    return window_cli.build_parser("linux-window").parse_args(list(argv))


def test_help_documents_the_workflow():
    text = window_cli.build_parser("linux-window").format_help()
    for command in window_cli.COMMANDS:
        assert command in text
    assert "untrusted" in text


def test_requests_map_to_session_operations(monkeypatch):
    sent = []
    monkeypatch.setattr(window_cli, "resolve_session", lambda explicit: explicit or "a" * 16)
    monkeypatch.setattr(window_cli, "request", lambda session, op, args=None: sent.append((session, op, args)) or {})
    window_cli.execute(parse("press", "h1"))
    window_cli.execute(parse("set-text", "e1", "hello", "--session", "b" * 16))
    window_cli.execute(parse("set-text", "e1", "-"), stdin=io.StringIO("from stdin"))
    window_cli.execute(parse("observe"))
    window_cli.execute(parse("release"))
    assert sent == [
        ("a" * 16, "press", {"button": "h1"}),
        ("b" * 16, "set_text", {"editable": "e1", "text": "hello"}),
        ("a" * 16, "set_text", {"editable": "e1", "text": "from stdin"}),
        ("a" * 16, "observe", {}),
        ("a" * 16, "release", None),
    ]


def test_select_validates_numbers():
    with pytest.raises(SessionError):
        window_cli.execute(parse("select", "--idle-minutes", "0"))


def test_main_reports_errors_on_stderr(monkeypatch, capsys):
    def fail(explicit):
        raise SessionError("No window is selected")

    monkeypatch.setattr(window_cli, "resolve_session", fail)
    assert window_cli.main(["observe"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "No window is selected" in captured.err


def test_main_prints_json(monkeypatch, capsys):
    monkeypatch.setattr(window_cli, "active_sessions", lambda: ["c" * 16])
    assert window_cli.main(["sessions"]) == 0
    assert json.loads(capsys.readouterr().out) == {"sessions": ["c" * 16]}


def test_apps_lists_installed_apps(monkeypatch):
    from desktop_control import app_launcher

    monkeypatch.setattr(app_launcher, "list_apps", lambda: [{"id": "a.desktop", "name": "A"}])
    assert window_cli.execute(parse("apps")) == {"apps": [{"id": "a.desktop", "name": "A"}]}


def test_open_runs_the_confirmed_launch_flow(monkeypatch):
    from desktop_control import app_launcher

    calls = []
    monkeypatch.setattr(app_launcher, "open_app", lambda app_id, **options: calls.append((app_id, options)) or {})
    window_cli.execute(parse("open", "org.gnome.Calculator.desktop", "--idle-minutes", "5"))
    assert calls == [("org.gnome.Calculator.desktop",
                      {"timeout": 600, "idle_minutes": 5.0, "accessibility": "vercel"})]


def test_open_takes_exactly_one_app_id():
    with pytest.raises(SystemExit):
        parse("open", "a.desktop", "extra")
    with pytest.raises(SessionError):
        window_cli.execute(parse("open", "a.desktop", "--timeout", "0"))
