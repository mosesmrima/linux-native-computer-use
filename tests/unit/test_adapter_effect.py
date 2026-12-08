import json

import pytest

pytest.importorskip("gi")

from desktop_control.codex_window import WindowTools  # noqa: E402
from desktop_control.effects import summarize_adapter  # noqa: E402


class Scope:
    def __init__(self, reply):
        self.reply = reply

    def press_button(self, handle):
        return self.reply

    def replace_text(self, handle, text):
        return self.reply


def value(items):
    return json.loads(items[0]["text"])


def test_press_forwards_the_adapter_effect():
    reply = {"effect": "observed", "disposition": "delivered_verified", "details": {"witness_diff": "x" * 999},
             "post_state": {"secret": "ignored"}}
    result = value(WindowTools(Scope(reply)).dispatch("window_press", {"button": "h"}))
    assert result["accepted"] is True
    assert result["adapter_effect"]["effect"] == "observed"
    assert result["adapter_effect"]["disposition"] == "delivered_verified"
    assert len(result["adapter_effect"]["witness_diff"]) < 200
    assert "post_state" not in result["adapter_effect"]


def test_native_adapter_has_no_adapter_effect():
    result = value(WindowTools(Scope(None)).dispatch("window_set_text", {"editable": "e", "text": "t"}))
    assert result == {"accepted": True}


def test_summarize_adapter_ignores_unknown_shapes():
    assert summarize_adapter(None) is None
    assert summarize_adapter({"unrelated": 1}) is None
    assert summarize_adapter({"effect": 3}) is None
