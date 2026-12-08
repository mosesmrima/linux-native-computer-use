import pytest

from desktop_control import vercel_verbs as vv


def test_vendor_actions_mapping():
    assert vv.vendor_actions(["Toggle", "Click", "SetFocus"], value_role=False) == {"toggle", "check", "uncheck", "click"}
    assert vv.vendor_actions(["SetValue"], value_role=True) == {"set_value"}
    # A text field's SetValue is set-text/clear, never a numeric set-value.
    assert vv.vendor_actions(["SetValue", "TypeText"], value_role=False) == frozenset()
    assert vv.vendor_actions(["Expand", "Collapse", "Select"], value_role=False) == {"expand", "collapse", "select_option"}
    assert vv.vendor_actions("Click", value_role=False) == frozenset()
    assert vv.vendor_actions([1, None, "RightClick"], value_role=False) == frozenset()


def test_vendor_commands_never_add_headed_or_force():
    ref = "@sabc:e5"
    assert vv.vendor_command("toggle", ref, {}) == (["toggle", ref], None)
    assert vv.vendor_command("clear", ref, {}) == (["clear", ref], None)
    assert vv.vendor_command("set_value", ref, {"value": 40.0}) == (["set-value", ref, "--stdin"], "40")
    assert vv.vendor_command("set_value", ref, {"value": 2.5}) == (["set-value", ref, "--stdin"], "2.5")
    assert vv.vendor_command("select_option", ref, {"value": "-rf"}) == (["select", ref, "--", "-rf"], None)
    for action in ("click", "toggle", "check", "uncheck", "expand", "collapse", "clear", "set_value", "select_option"):
        arguments, _ = vv.vendor_command(action, ref, {"value": 1.0 if action == "set_value" else "x"})
        assert "--headed" not in arguments and "--force" not in arguments
    with pytest.raises(ValueError):
        vv.vendor_command("select_option", ref, {"value": ""})
    with pytest.raises(LookupError):
        vv.vendor_command("scroll", ref, {})


@pytest.mark.parametrize("combo", ["escape", "Return", "ctrl+a", "shift+tab", "ctrl+shift+z", "f12", "pagedown"])
def test_key_combos_accepted(combo):
    assert vv.check_combo(combo) == combo.casefold()


@pytest.mark.parametrize("combo", ["", "ctrl+", "super+l", "rm -rf", "a b", "ctrl+alt+shift+ctrl+x", "f13",
                                   "--headed", "escape\n", 5, None])
def test_key_combos_rejected(combo):
    with pytest.raises(ValueError):
        vv.check_combo(combo)


def test_refusal_messages_explain_headless_limits():
    text = vv.refusal_message("select", "POLICY_DENIED", "select takes key focus")
    assert "POLICY_DENIED" in text and "headless" in text and "select takes key focus" in text
    assert "UNKNOWN" in vv.refusal_message("click", "UNKNOWN")
    assert len(vv.refusal_message("click", "ACTION_FAILED", "x" * 5000)) < 500
