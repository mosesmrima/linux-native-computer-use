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


def test_select_no_verify_is_passed_to_the_session(monkeypatch):
    calls = []
    monkeypatch.setattr(window_cli, "start", lambda pid, **kwargs: calls.append((pid, kwargs)) or {})
    window_cli.execute(parse("select", "--pid", "7", "--no-verify"))
    window_cli.execute(parse("select"))
    assert calls[0][1]["verify"] is False
    assert calls[1][1]["verify"] is True


def test_select_app_reaches_the_session(monkeypatch):
    calls = []
    monkeypatch.setattr(window_cli, "start", lambda pid, **kw: calls.append((pid, kw)) or {"session_id": "a" * 16})
    window_cli.execute(parse("select", "--app", "org.gnome.Calculator", "--pid", "42"))
    assert calls[0][0] == 42 and calls[0][1]["app"] == "org.gnome.Calculator"
    window_cli.execute(parse("select"))
    assert calls[1][1]["app"] is None


@pytest.mark.parametrize("bad", ["", "x" * 600, "a\0b", "-rf"])
def test_select_rejects_bad_app_names(bad):
    with pytest.raises(SessionError):
        window_cli.execute(parse("select", f"--app={bad}"))


def test_grants_lists_and_revokes(monkeypatch):
    from types import SimpleNamespace

    record = SimpleNamespace(public=lambda: {"app": "gedit"})
    monkeypatch.setattr(window_cli.grant_store, "load", lambda: (record,))
    monkeypatch.setattr(window_cli.grant_store, "revoke", lambda app: (app,))
    assert window_cli.execute(parse("grants")) == {"grants": [{"app": "gedit"}]}
    assert window_cli.execute(parse("grants", "--revoke", "gedit")) == {"revoked": ["gedit"]}


def test_grants_has_no_way_to_add_a_record():
    with pytest.raises(SystemExit):
        parse("grants", "--add", "gedit")
    assert "grants" in window_cli.COMMANDS and "grants" not in window_cli.load_operations()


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
                      {"timeout": 600, "idle_minutes": 5.0, "accessibility": "vercel", "verify": True})]


def test_open_takes_exactly_one_app_id():
    with pytest.raises(SystemExit):
        parse("open", "a.desktop", "extra")
    with pytest.raises(SessionError):
        window_cli.execute(parse("open", "a.desktop", "--timeout", "0"))
