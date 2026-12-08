"""SemanticWindow / VercelWindow handles, surfaces and dispatch, on fake AT-SPI trees."""

import pytest

from fake_atspi import Node, R, S, ValueIface, install_text

from desktop_control import vercel_accessibility as va
from desktop_control.semantics import AccessibleRef, SemanticWindow

BASE = (S.SENSITIVE, S.SHOWING)


def build_app(*, dialog=False, second_main=False):
    switch = Node(R.CHECK_BOX, "Wi-Fi", states=(*BASE, S.CHECKABLE), actions=("toggle",), path="/a/switch")
    button = Node(R.PUSH_BUTTON, "Save as", actions=("click",), path="/a/save")
    field = Node(R.ENTRY, "Name", states=(*BASE, S.EDITABLE), text="hello", path="/a/name")
    secret = Node(R.PASSWORD_TEXT, "Password", states=(*BASE, S.EDITABLE), text="hunter2", path="/a/pw")
    slider = Node(R.SLIDER, "Volume", value=ValueIface(0, 100, 0), path="/a/volume")
    label = Node(R.LABEL, "status idle", text="status idle", path="/a/status")
    main = Node(R.FRAME, "Fixture", states=(*BASE, S.ACTIVE), path="/a/main",
                children=[Node(R.PANEL, children=[label, switch, button, field, secret, slider], path="/a/panel")])
    tops = [main]
    if dialog:
        cancel = Node(R.PUSH_BUTTON, "Cancel", actions=("click",), path="/a/cancel")
        tops.append(Node(R.FRAME, "Save changes?", states=(*BASE, S.MODAL), path="/a/dialog", children=[cancel]))
    if second_main:
        other = Node(R.PUSH_BUTTON, "Delete all", actions=("click",), path="/a/otherbutton")
        tops.append(Node(R.FRAME, "Another document", states=BASE, path="/a/other", children=[other]))
    return Node(R.APPLICATION, "fixture", path="/a/root", children=tops)


def semantic(app):
    return SemanticWindow(app, AccessibleRef(":1.42", "/a/main"))


def rows_by_name(tree):
    return {row["name"]: row for row in tree}


def test_observe_reports_generic_handles_and_keeps_legacy_keys(monkeypatch):
    install_text(monkeypatch)
    rows = rows_by_name(semantic(build_app()).observe())
    assert rows["Wi-Fi"]["actions"] == ["toggle", "check", "uncheck"] and "button" not in rows["Wi-Fi"]
    save = rows["Save as"]
    assert save["button"] == save["handle"] and save["actions"] == ["press", "click"]
    name = rows["Name"]
    assert name["editable"] == name["handle"] and name["text"] == "hello"
    assert name["actions"] == ["set-text", "clear"]
    assert rows["Volume"]["actions"] == ["set-value"]
    assert "handle" not in rows["status idle"]
    assert "Password" not in rows  # protected fields are never observed


def test_dialogs_of_the_app_are_included_but_other_main_windows_are_not(monkeypatch):
    install_text(monkeypatch)
    window = semantic(build_app(dialog=True, second_main=True))
    rows = rows_by_name(window.observe())
    assert rows["Save changes?"]["surface"] == "dialog"
    assert rows["Cancel"]["actions"] == ["press", "click"]
    assert "Delete all" not in rows and "Another document" not in rows
    assert window.open_surfaces() == [{"kind": "dialog", "name": "Save changes?"}]


def test_perform_consumes_handles_and_rechecks_scope(monkeypatch):
    install_text(monkeypatch)
    app = build_app()
    window = semantic(app)
    rows = rows_by_name(window.observe())
    handle = rows["Wi-Fi"]["handle"]
    assert window.perform(handle, "check") == {"accepted": True, "changed": True}
    with pytest.raises(LookupError, match="outside the current observation"):
        window.perform(handle, "toggle")  # single use
    rows = rows_by_name(window.observe())
    with pytest.raises(LookupError, match="does not support"):
        window.perform(rows["Volume"]["handle"], "toggle")
    rows = rows_by_name(window.observe())
    assert window.perform(rows["Volume"]["handle"], "set_value", value=55.0)["value"] == 55.0
    rows = rows_by_name(window.observe())
    window.perform(rows["Name"]["handle"], "clear")
    assert app.children[0].children[0].children[3].text == ""


def test_handles_for_a_closed_dialog_fail(monkeypatch):
    install_text(monkeypatch)
    app = build_app(dialog=True)
    window = semantic(app)
    cancel = rows_by_name(window.observe())["Cancel"]["handle"]
    app.children.pop()  # the dialog closed
    with pytest.raises(LookupError, match="no longer in the selected window"):
        window.perform(cancel, "click")


def test_contains_text_and_atspi_key_refusal(monkeypatch):
    install_text(monkeypatch)
    window = semantic(build_app(dialog=True))
    assert window.contains_text("STATUS idle") and window.contains_text("Save changes")
    assert not window.contains_text("hunter2")  # password text is never searched
    with pytest.raises(NotImplementedError, match="atspi adapter"):
        window.send_key("escape")


class FakeVercel(va.VercelWindow):
    """VercelWindow without the binary: _call is recorded and snapshot refs are injected."""

    shortcut_loader = staticmethod(lambda schema, path=None: None)  # no real GNOME settings in unit tests

    def __init__(self, app, proven, *, fail=None, unaddressable=()):
        self.binary, self.refs, self.proven, self.native_roots = "agent-desktop", {}, {}, set()
        self._scoped_root, self.state, self.calls = None, None, []
        self.fake_proven, self.fail, self.unaddressable = proven, fail, set(unaddressable)
        SemanticWindow.__init__(self, app, AccessibleRef(":1.42", "/a/main"))
        self.window_id, self.pid, self.qt = va.window_id_for(self.window), 4242, False

    def _snapshot(self, window):
        if window.path in self.unaddressable:
            raise va.VendorRefusal("snapshot", "APP_NOT_FOUND")
        return {AccessibleRef(":1.42", path): (f"@s1:{path}", actions)
                for path, actions in self.fake_proven.items() if path.startswith(window.path[:3])}

    def _call(self, *arguments, stdin=None):
        self.calls.append((arguments, stdin))
        if self.fail:
            raise va.VendorRefusal(arguments[0], self.fail)
        return {"disposition": {"delivery": "delivered_verified"}}


PROVEN = {"/a/switch": ["Toggle", "Click"], "/a/save": ["Click"], "/a/name": ["SetValue", "Click"],
          "/a/volume": ["SetValue"]}


def test_vercel_observe_offers_only_proven_vendor_actions(monkeypatch):
    install_text(monkeypatch)
    window = FakeVercel(build_app(), {"/a/switch": ["Toggle"], "/a/name": ["SetValue"]})
    rows = rows_by_name(window.observe())
    assert rows["Wi-Fi"]["actions"] == ["toggle", "check", "uncheck"]
    assert rows["Wi-Fi"]["action_backend"] == "vercel"
    assert rows["Name"]["actions"] == ["set-text", "clear"]
    assert "handle" not in rows["Save as"] and "button" not in rows["Save as"]  # not proven, no handle


def test_vercel_perform_routes_to_agent_desktop(monkeypatch):
    install_text(monkeypatch)
    window = FakeVercel(build_app(), PROVEN)
    rows = rows_by_name(window.observe())
    assert window.perform(rows["Wi-Fi"]["handle"], "uncheck") == {"accepted": True, "delivery": "delivered_verified"}
    rows = rows_by_name(window.observe())
    window.perform(rows["Volume"]["handle"], "set_value", value=40.0)
    rows = rows_by_name(window.observe())
    window.perform(rows["Name"]["handle"], "clear")
    assert [call[0][0] for call in window.calls] == ["uncheck", "set-value", "clear"]
    assert window.calls[1] == (("set-value", "@s1:/a/volume", "--stdin"), "40")


@pytest.mark.parametrize("value", [150.0, -1.0, float("nan"), float("inf")])
def test_vercel_set_value_checks_the_range_before_agent_desktop(monkeypatch, value):
    install_text(monkeypatch)
    window = FakeVercel(build_app(), PROVEN)
    rows = rows_by_name(window.observe())
    with pytest.raises(ValueError, match="between"):
        window.perform(rows["Volume"]["handle"], "set_value", value=value)
    assert window.calls == []


def test_vercel_select_falls_back_only_when_unmappable(monkeypatch):
    install_text(monkeypatch)
    tabs = Node(R.PAGE_TAB_LIST, selection=True, path="/a/tabs",
                children=[Node(R.PAGE_TAB, "General"), Node(R.PAGE_TAB, "Network")])
    app = build_app()
    app.children[0].children[0].children.append(tabs)
    tabs.parent = app.children[0].children[0]
    window = FakeVercel(app, {"/a/tabs": ["Select"]}, fail="ACTION_NOT_SUPPORTED")
    handle = next(row["handle"] for row in window.observe() if row["role"] == "page tab list")
    assert window.perform(handle, "select_option", value="Network")["action_backend"] == "atspi"
    assert tabs.selection.selected == [1]
    window.fail = "POLICY_DENIED"
    handle = next(row["handle"] for row in window.observe() if row["role"] == "page tab list")
    with pytest.raises(va.VendorRefusal, match="POLICY_DENIED"):
        window.perform(handle, "select_option", value="General")
    assert tabs.selection.selected == [1]


def test_vercel_unaddressable_surface_uses_native_actions(monkeypatch):
    install_text(monkeypatch)
    window = FakeVercel(build_app(dialog=True), PROVEN, unaddressable={"/a/dialog"})
    rows = rows_by_name(window.observe())
    assert rows["Cancel"]["action_backend"] == "atspi"
    window.perform(rows["Cancel"]["handle"], "click")
    assert window.calls == []


def test_vercel_key_requires_the_approved_window_to_be_active(monkeypatch):
    install_text(monkeypatch)
    app = build_app()
    window = FakeVercel(app, PROVEN)
    assert window.send_key("ctrl+a") == {"accepted": True, "delivery": "delivered_verified", "key": "ctrl+a"}
    assert window.calls[-1][0] == ("press", "ctrl+a", "--window-id", window.window_id)
    app.children[0].state_set.states.discard(S.ACTIVE)
    with pytest.raises(LookupError, match="active window"):
        window.send_key("escape")
    with pytest.raises(ValueError):
        window.send_key("super+l")
    assert len(window.calls) == 1


def test_vercel_key_refuses_desktop_shortcuts(monkeypatch):
    from test_key_policy import FakeSettings

    install_text(monkeypatch)
    window = FakeVercel(build_app(), PROVEN)
    media = FakeSettings({"custom-keybindings": ["/c/0/"]})
    custom = FakeSettings({"binding": "F9"})
    window.shortcut_loader = lambda schema, path=None: custom if path else (
        media if schema.endswith("media-keys") else None)
    for combo in ("ctrl+alt+t", "alt+tab", "alt+f2", "f9"):
        with pytest.raises(ValueError, match="desktop shortcut"):
            window.send_key(combo)
    assert window.calls == []
    window.send_key("f2")
    assert len(window.calls) == 1


def test_vercel_key_targets_an_active_dialog(monkeypatch):
    install_text(monkeypatch)
    app = build_app(dialog=True)
    app.children[0].state_set.states.discard(S.ACTIVE)
    app.children[1].state_set.states.add(S.ACTIVE)
    window = FakeVercel(app, PROVEN)
    window.send_key("escape")
    assert window.calls[-1][0][-1] == va.window_id_for(AccessibleRef(":1.42", "/a/dialog"))


def test_handles_never_look_like_options(monkeypatch):
    from desktop_control import semantics

    monkeypatch.setattr(semantics.secrets, "token_urlsafe", lambda n: "-starts-with-dash")
    assert not semantics.new_handle().startswith("-")


def test_a_dialog_closing_during_observe_is_skipped(monkeypatch):
    from gi.repository import GLib

    install_text(monkeypatch)
    app = build_app(dialog=True)
    dialog = app.children[1]

    def gone(*_args):
        raise GLib.Error("Object does not exist")

    monkeypatch.setattr(dialog.children[0], "get_state_set", gone)
    rows = rows_by_name(semantic(app).observe())
    assert "Wi-Fi" in rows and rows["Save changes?"]["surface"] == "dialog" and "Cancel" not in rows
