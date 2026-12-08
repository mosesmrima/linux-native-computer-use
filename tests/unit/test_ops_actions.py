import importlib

import pytest

from desktop_control import window_ops
from desktop_control.window_cli import build_parser, execute
from desktop_control.window_session import SessionError, WindowGrant

window_ops.load()  # register plugins in their declared order before touching one directly
ops_actions = importlib.import_module("desktop_control.ops_actions")

VERBS = ("click", "toggle", "check", "uncheck", "select_option", "expand", "collapse", "scroll", "set_value",
         "clear", "key")


def test_actions_registered_and_only_wait_is_read_only():
    registry = window_ops.load()
    for name in VERBS:
        assert registry[name].mutating, name
    assert not registry["wait"].mutating
    # "select" stays the window chooser; choosing an option is select-option.
    assert window_ops.get("select_option").command == "select-option"


class FakeScope:
    def __init__(self, texts=(), surfaces=()):
        self.calls, self.texts, self.surfaces = [], list(texts), list(surfaces)

    def perform(self, handle, action, **params):
        self.calls.append((handle, action, params))
        return {"accepted": True}

    def send_key(self, combo):
        self.calls.append(("key", combo))
        return {"accepted": True}

    def contains_text(self, text):
        return self.texts.pop(0) if self.texts else False

    def open_surfaces(self):
        return self.surfaces.pop(0) if self.surfaces else []


class FakeTools:
    def __init__(self, scope):
        self.scope = scope


def grant_with(scope):
    grant = WindowGrant(verify=False)  # dispatch only; effects.py has its own tests
    grant.description = {"session_id": "a" * 16}
    grant.tools = FakeTools(scope)
    grant.gate = type("Gate", (), {"require_open": lambda self: None})()
    return grant


def test_grant_dispatches_verbs_with_validated_arguments():
    scope = FakeScope()
    grant = grant_with(scope)
    grant.handle("toggle", {"handle": "h1"})
    grant.handle("select_option", {"handle": "h2", "value": "Blue"})
    grant.handle("select_option", {"handle": "h3"})
    grant.handle("scroll", {"handle": "h4", "direction": "up", "amount": 2})
    grant.handle("set_value", {"handle": "h5", "value": 3})
    grant.handle("key", {"combo": "escape"})
    assert scope.calls == [
        ("h1", "toggle", {}), ("h2", "select_option", {"value": "Blue"}), ("h3", "select_option", {"value": None}),
        ("h4", "scroll", {"direction": "up", "amount": 2}), ("h5", "set_value", {"value": 3.0}), ("key", "escape"),
    ]
    for op, args in (("scroll", {"handle": "h", "direction": "sideways"}), ("set_value", {"handle": "h", "value": "x"}),
                     ("click", {}), ("key", {"combo": 1}), ("toggle", {"handle": "h", "extra": 1})):
        with pytest.raises(SessionError):
            grant.handle(op, args)


def test_wait_polls_until_text_appears_or_times_out():
    clock = iter(range(100)).__next__
    scope = FakeScope(texts=[False, False, True])
    args = {"text": "Saved", "surface": None, "gone": False, "timeout": 10.0}
    result = ops_actions.run_wait(grant_with(scope), args, clock=clock, sleep=lambda _s: None)
    assert result["matched"] is True
    scope = FakeScope()
    result = ops_actions.run_wait(grant_with(scope), {**args, "timeout": 3.0}, clock=iter(range(100)).__next__,
                                  sleep=lambda _s: None)
    assert result["matched"] is False


def test_wait_for_surface_and_gone():
    dialog = [{"kind": "dialog", "name": "Save changes?"}]
    scope = FakeScope(surfaces=[[], dialog])
    args = {"text": None, "surface": "any", "gone": False, "timeout": 5.0}
    result = ops_actions.run_wait(grant_with(scope), args, clock=iter(range(100)).__next__, sleep=lambda _s: None)
    assert result["surfaces"] == dialog
    scope = FakeScope(surfaces=[dialog, []])
    result = ops_actions.run_wait(grant_with(scope), {**args, "surface": "dialog", "gone": True},
                                  clock=iter(range(100)).__next__, sleep=lambda _s: None)
    assert result["matched"] is True
    scope = FakeScope(surfaces=[[{"kind": "menu", "name": ""}]] * 9)
    result = ops_actions.run_wait(grant_with(scope), {**args, "surface": "dialog", "timeout": 2.0},
                                  clock=iter(range(100)).__next__, sleep=lambda _s: None)
    assert result["matched"] is False


@pytest.mark.parametrize("args", [
    {"text": None, "surface": None, "gone": False, "timeout": 5.0},
    {"text": "a", "surface": "menu", "gone": False, "timeout": 5.0},
    {"text": "a", "surface": None, "gone": False, "timeout": 31.0},
    {"text": "a", "surface": None, "gone": False, "timeout": 0.0},
    {"text": "", "surface": None, "gone": False, "timeout": 1.0},
])
def test_wait_rejects_bad_arguments(args):
    with pytest.raises(ValueError):
        ops_actions.run_wait(grant_with(FakeScope()), args)


def test_cli_parses_new_commands(monkeypatch):
    sent = []
    monkeypatch.setattr("desktop_control.window_cli.request", lambda session, op, args=None: sent.append((op, args)))
    monkeypatch.setattr("desktop_control.window_cli.resolve_session", lambda explicit: "b" * 16)
    parser = build_parser("linux-window")
    for argv in (["select-option", "H", "Blue"], ["select-option", "H"], ["scroll", "H", "--direction", "up"],
                 ["set-value", "H", "-2.5"], ["key", "ctrl+a"], ["wait", "--surface", "dialog", "--timeout", "3"],
                 ["wait", "--text", "Saved", "--gone"], ["uncheck", "H"]):
        execute(parser.parse_args(argv))
    assert sent == [
        ("select_option", {"handle": "H", "value": "Blue"}), ("select_option", {"handle": "H", "value": None}),
        ("scroll", {"handle": "H", "direction": "up", "amount": 3}), ("set_value", {"handle": "H", "value": -2.5}),
        ("key", {"combo": "ctrl+a"}),
        ("wait", {"text": None, "surface": "dialog", "gone": False, "timeout": 3.0}),
        ("wait", {"text": "Saved", "surface": None, "gone": True, "timeout": 10.0}),
        ("uncheck", {"handle": "H"}),
    ]
