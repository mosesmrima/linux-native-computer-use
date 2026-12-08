from types import SimpleNamespace

import pytest

from desktop_control import effects
from desktop_control.effects import Node, Verifier, diff


def node(name, role="label", value=None, states=(), depth=1):
    return Node(role=role, name=name, value=value, states=tuple(states), depth=depth)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def verifier(witnesses, *, field_texts=(), settle=1.0):
    """A Verifier whose reads come from a script of witnesses (the last one repeats)."""
    clock = Clock()
    reads = list(witnesses)
    texts = list(field_texts)

    def read(_scope):
        return reads.pop(0) if len(reads) > 1 else reads[0]

    def read_field(_scope, _ref):
        return texts.pop(0) if len(texts) > 1 else (texts[0] if texts else None)

    return Verifier(read=read, read_field=read_field, field_ref=lambda _s, _h: "ref", clock=clock,
                    sleep=clock.sleep, settle_seconds=settle, interval=0.05), clock


def test_diff_reports_changed_added_and_removed():
    before = (node("display", value="2"), node("OK", role="push button"), node("old"))
    after = (node("display", value="24"), node("OK", role="push button", states=("checked",)), node("new"), node("x"))
    result = diff(before, after)
    assert result["added"] + result["removed"] + len(result["changed"]) >= 2
    assert any("'2' -> '24'" in line for line in result["changed"])
    assert any("checked" in line for line in result["changed"])


def test_diff_of_identical_witnesses_is_empty():
    witness = (node("a"), node("b"))
    assert diff(witness, witness) == {"changed": [], "added": 0, "removed": 0}


def test_diff_limits_and_truncates_lines():
    before = tuple(node(f"n{i}", value="a" * 500) for i in range(40))
    after = tuple(node(f"n{i}", value="b" * 500) for i in range(40))
    result = diff(before, after)
    assert len(result["changed"]) <= effects.MAX_CHANGES + 1
    assert all(len(line) < 400 for line in result["changed"])
    assert result["changed"][-1].startswith("...")


def test_press_with_visible_change_is_verified_without_waiting_out_the_settle_time():
    check, clock = verifier([(node("0"),), (node("0"),), (node("7"),)])
    probe = check.before(object(), "press", {"button": "h"})
    effect = check.after(probe, {"accepted": True})
    assert effect["verified"] is True
    assert effect["changed"]
    assert clock.now < 1.0
    assert 0 <= effect["waited_ms"] <= 1000


def test_press_without_change_is_unverified_after_bounded_settle():
    check, clock = verifier([(node("0"),)], settle=0.3)
    probe = check.before(object(), "press", {"button": "h"})
    effect = check.after(probe, {"accepted": True})
    assert effect == {"verified": False, "changed": [], "added": 0, "removed": 0,
                      "waited_ms": effect["waited_ms"]}
    assert 0.3 <= clock.now < 0.5


def test_adapter_reported_effect_counts_as_verification():
    check, _ = verifier([(node("0"),)], settle=0.1)
    probe = check.before(object(), "press", {"button": "h"})
    effect = check.after(probe, {"accepted": True, "adapter_effect": {"effect": "observed"}})
    assert effect["verified"] is True
    assert effect["adapter"] == {"effect": "observed"}


def test_adapter_not_observed_does_not_override_our_witness():
    check, _ = verifier([(node("0"),)], settle=0.1)
    probe = check.before(object(), "press", {"button": "h"})
    effect = check.after(probe, {"accepted": True, "adapter_effect": {"effect": "not_observed"}})
    assert effect["verified"] is False


def test_set_text_reads_back_the_field():
    check, _ = verifier([(node("f", value="old"),), (node("f", value="new"),)], field_texts=["old", "new"])
    probe = check.before(object(), "set_text", {"editable": "h", "text": "new"})
    effect = check.after(probe, {"accepted": True})
    assert effect["verified"] is True
    assert effect["text_matches"] is True


def test_set_text_that_did_not_land_is_unverified_even_if_something_else_changed():
    check, _ = verifier([(node("f", value="old"),), (node("f", value="ne"),)], field_texts=["old", "ne"], settle=0.2)
    probe = check.before(object(), "set_text", {"editable": "h", "text": "new"})
    effect = check.after(probe, {"accepted": True})
    assert effect["verified"] is False
    assert effect["text_matches"] is False


def test_set_text_to_same_value_is_verified_by_read_back():
    check, _ = verifier([(node("f", value="same"),)], field_texts=["same"])
    probe = check.before(object(), "set_text", {"editable": "h", "text": "same"})
    assert check.after(probe, {"accepted": True})["verified"] is True


def test_read_failures_become_an_unverified_effect_but_revocation_propagates():
    def broken(_scope):
        raise LookupError("The selected accessible window no longer exists")

    check = Verifier(read=broken, field_ref=lambda _s, _h: None)
    probe = check.before(object(), "press", {"button": "h"})
    effect = check.after(probe, {"accepted": True})
    assert effect["verified"] is False and "no longer exists" in effect["error"]

    def revoked(_scope):
        raise PermissionError("window closed")

    with pytest.raises(PermissionError):
        Verifier(read=revoked).before(object(), "press", {"button": "h"})


def test_adapter_observed_never_verifies_set_text_whose_read_back_failed():
    reads = iter([(node("f", value="old"),)])

    def read(_scope):
        try:
            return next(reads)
        except StopIteration:
            raise LookupError("field gone") from None

    check = Verifier(read=read, read_field=lambda _s, _r: "new", field_ref=lambda _s, _h: "ref")
    probe = check.before(object(), "set_text", {"editable": "h", "text": "new"})
    effect = check.after(probe, {"accepted": True, "adapter_effect": {"effect": "observed"}})
    assert effect["verified"] is False
    assert "field gone" in effect["error"]


def test_attach_keeps_result_keys_and_adds_effect():
    check, _ = verifier([(node("0"),), (node("1"),)])
    probe = check.before(object(), "press", {"button": "h"})
    result = check.attach(probe, {"accepted": True, "adapter_effect": {"effect": "observed"}})
    assert result["accepted"] is True
    assert "adapter_effect" not in result
    assert result["effect"]["verified"] is True


def test_field_ref_uses_the_observed_handle():
    ref = object()
    scope = SimpleNamespace(observed={"h": SimpleNamespace(ref=ref, action="editable")})
    assert effects.field_ref(scope, "h") is ref
    assert effects.field_ref(scope, "missing") is None


class FakeState:
    def __init__(self, nicks):
        self.nicks = nicks

    def get_states(self):
        return [SimpleNamespace(value_nick=nick) for nick in self.nicks]


class FakeNode:
    def __init__(self, name, role, nicks=(), text=None):
        self.name, self.role, self.nicks, self.text = name, role, nicks, text

    def get_name(self):
        return self.name

    def get_role_name(self):
        return self.role

    def get_state_set(self):
        return FakeState(self.nicks)


def test_read_witness_records_names_states_and_values(monkeypatch):
    nodes = [(FakeNode("Calculator", "frame", ("active", "showing")), 0),
             (FakeNode("7", "push button", ("sensitive", "focused", "showing")), 1),
             (FakeNode("", "text", ("editable",), text="12"), 1)]
    scope = SimpleNamespace(_root=lambda: "root", _same_provider=lambda _n: True)
    monkeypatch.setattr(effects, "_walk", lambda root, accept, limit=0: iter(nodes))
    monkeypatch.setattr(effects, "_node_value", lambda n: n.text)
    witness = effects.read_witness(scope)
    assert witness[1] == Node("push button", "7", None, ("sensitive", "showing"), 1)
    assert witness[2].value == "12"
    assert "focused" not in witness[1].states and "active" not in witness[0].states


def test_read_witness_includes_the_apps_own_surfaces(monkeypatch):
    from gi.repository import GLib

    dialog, closing = FakeNode("Save as", "dialog"), FakeNode("Gone", "menu")
    trees = {"main": [(FakeNode("7", "push button"), 1)], dialog: [(FakeNode("Save", "push button"), 1)]}

    def walk(root, accept, limit=0):
        if root is closing:
            raise GLib.Error("the menu closed while it was read")
        assert limit == (effects.MAX_NODES if root == "main" else effects.MAX_SURFACE_NODES)
        return iter(trees[root])

    scope = SimpleNamespace(_roots=lambda: [("main", None), (dialog, "dialog"), (closing, "menu")],
                            _same_provider=lambda _n: True)
    monkeypatch.setattr(effects, "_walk", walk)
    monkeypatch.setattr(effects, "_node_value", lambda n: None)
    witness = effects.read_witness(scope)
    assert [(n.role, n.name) for n in witness] == [("push button", "7"), ("surface:dialog", "Save as"),
                                                   ("push button", "Save")]
    # A dialog closing after the action shows up as removed nodes, i.e. an observed effect.
    after = tuple(n for n in witness if not n.role.startswith("surface") and n.name != "Save")
    assert effects.diff(witness, after)["removed"] == 2


def test_read_witness_main_window_error_propagates(monkeypatch):
    from gi.repository import GLib

    def walk(root, accept, limit=0):
        raise GLib.Error("main window gone")

    monkeypatch.setattr(effects, "_walk", walk)
    with pytest.raises(GLib.Error):
        effects.read_witness(SimpleNamespace(_root=lambda: "main", _same_provider=lambda _n: True))
