from contextlib import ExitStack

import pytest
from gi.repository import GLib

from desktop_control import status_indicator as si

INFO = si.IndicatorInfo(session_id="a" * 16, title="Calc <b>&", application="Calculator")


class FakeInvocation:
    def __init__(self):
        self.value = None
        self.error = None

    def return_value(self, value):
        self.value = value

    def return_dbus_error(self, name, message):
        self.error = (name, message)


class FakeBus:
    def __init__(self, *, watcher=True, register_fails=False, strict=False):
        self.watcher = watcher
        self.strict = strict
        self.watcher_saw = None
        self.register_fails = register_fails
        self.objects = {}
        self.next_id = 0
        self.calls = []
        self.subscriptions = {}
        self.closed = False

    def register_object(self, path, info, method, get_property, set_property):
        if self.register_fails:
            raise GLib.Error("cannot export")
        self.next_id += 1
        self.objects[self.next_id] = (path, info.name, method)
        return self.next_id

    def unregister_object(self, registration):
        return self.objects.pop(registration, None) is not None

    def signal_subscribe(self, sender, interface, member, path, arg0, flags, callback):
        self.next_id += 1
        self.subscriptions[self.next_id] = (member, arg0, callback)
        return self.next_id

    def signal_unsubscribe(self, subscription):
        self.subscriptions.pop(subscription)

    def is_closed(self):
        return self.closed

    def call_sync(self, owner, path, interface, method, params, reply_type, flags, timeout, cancellable):
        self.calls.append((owner, method, params.unpack() if params else ()))
        if method == "RequestName":
            return GLib.Variant("(u)", (1,))
        if method == "RegisterStatusNotifierItem":
            if not self.watcher:
                raise GLib.Error("org.freedesktop.DBus.Error.ServiceUnknown")
            return GLib.Variant("()", ())
        return GLib.Variant("(u)", (1,))

    def call(self, owner, path, interface, method, params, reply_type, flags, timeout, cancellable, callback):
        """Asynchronous call answered from the default main context, like GDBus."""
        def finish():
            try:
                callback(self, self.call_sync(owner, path, interface, method, params, reply_type, flags,
                                              timeout, cancellable))
            except GLib.Error as error:
                callback(self, error)
            return GLib.SOURCE_REMOVE

        def watcher_reads_item():  # A strict watcher reads the item before it replies.
            self.watcher_saw = dispatch_to(self.objects, si.ITEM_PATH, "org.freedesktop.DBus.Properties",
                                           "GetAll", "(s)", (si.ITEM_INTERFACE,))
            GLib.idle_add(finish)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(watcher_reads_item if self.strict and self.watcher else finish)

    def call_finish(self, result):
        if isinstance(result, GLib.Error):
            raise result
        return result

    def methods(self, name):
        return [call for call in self.calls if call[1] == name]

    def emit_watcher(self, new_owner):
        for member, arg0, callback in list(self.subscriptions.values()):
            if member == "NameOwnerChanged" and arg0 == si.WATCHER:
                callback(self, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                         member, GLib.Variant("(sss)", (si.WATCHER, "", new_owner)))


def dispatch_to(objects, path, interface, method, signature, values):
    handler = next(method_ for path_, _name, method_ in objects.values() if path_ == path)
    invocation = FakeInvocation()
    handler(None, ":1.2", path, interface, method, GLib.Variant(signature, values), invocation)
    return invocation


def dispatch(indicator, path, interface, method, signature=None, values=()):
    invocation = FakeInvocation()
    params = GLib.Variant(signature, values) if signature else GLib.Variant("()", ())
    handler = indicator._item_call if path == si.ITEM_PATH else indicator._menu_call
    handler(None, ":1.1", path, interface, method, params, invocation)
    return invocation


@pytest.fixture
def stops():
    return []


@pytest.fixture
def indicator(stops):
    return si.StatusIndicator(FakeBus(), INFO, lambda: stops.append(True))


def test_plain_label_strips_controls_and_truncates():
    assert si.plain_label("a\nb\x1b[31m\tc") == "a b [31m c"
    long = si.plain_label("x" * 500)
    assert len(long) == si.MAX_TEXT and long.endswith("…")
    assert si.plain_label("   ") == ""


def test_tooltip_escapes_untrusted_title(indicator):
    title, body = indicator.tooltip_text()
    assert title == "Agent controlling Calc &lt;b&gt;&amp; (Calculator)"
    assert "a" * 16 in body


def test_menu_label_escapes_mnemonics():
    assert si.menu_label("my_window") == "my__window"


def test_layout_has_stop_and_session_items(indicator):
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetLayout", "(iias)", (0, -1, []))
    revision, (root_id, root_props, children) = invocation.value.unpack()
    assert revision >= 1 and root_id == 0
    assert root_props["children-display"] == "submenu"
    items = {child[0]: child[1] for child in children}
    assert items[si.STOP_ITEM]["label"] == "Stop agent access"
    assert items[si.SEPARATOR_ITEM]["type"] == "separator"
    assert "a" * 16 in items[si.SESSION_ITEM]["label"]
    assert items[si.SESSION_ITEM]["enabled"] is False


def test_layout_of_single_item(indicator):
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetLayout", "(iias)",
                          (si.STOP_ITEM, -1, ["label"]))
    _revision, (item_id, props, children) = invocation.value.unpack()
    assert item_id == si.STOP_ITEM and children == [] and set(props) == {"label"}


def test_unknown_menu_item_is_an_error(indicator):
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetLayout", "(iias)", (99, -1, []))
    assert invocation.error and invocation.value is None


def test_clicking_stop_revokes(indicator, stops):
    data = GLib.Variant("s", "")
    dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "Event", "(isvu)", (si.SESSION_ITEM, "clicked", data, 0))
    dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "Event", "(isvu)", (si.STOP_ITEM, "hovered", data, 0))
    assert stops == []
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "Event", "(isvu)",
                          (si.STOP_ITEM, "clicked", data, 0))
    assert stops == [True] and invocation.value.unpack() == ()


def test_event_group_revokes_and_reports_unknown_ids(indicator, stops):
    events = [(si.STOP_ITEM, "clicked", GLib.Variant("i", 0), 0), (42, "clicked", GLib.Variant("i", 0), 0)]
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "EventGroup", "(a(isvu))", (events,))
    assert stops == [True] and invocation.value.unpack() == ([42],)


def test_stop_failure_is_reported_not_raised():
    def broken():
        raise RuntimeError("boom")

    indicator = si.StatusIndicator(FakeBus(), INFO, broken)
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "Event", "(isvu)",
                          (si.STOP_ITEM, "clicked", GLib.Variant("s", ""), 0))
    assert invocation.error[0].endswith("StopFailed")


def test_menu_misc_methods(indicator):
    shown = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "AboutToShow", "(i)", (0,))
    assert shown.value.unpack() == (False,)
    group = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "AboutToShowGroup", "(ai)", ([0, 7],))
    assert group.value.unpack() == ([], [7])
    props = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetGroupProperties", "(aias)",
                     ([si.STOP_ITEM, 99], ["label"]))
    assert props.value.unpack() == ([(si.STOP_ITEM, {"label": "Stop agent access"})],)
    one = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetProperty", "(is)", (si.STOP_ITEM, "label"))
    assert one.value.unpack() == ("Stop agent access",)
    missing = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "GetProperty", "(is)", (si.STOP_ITEM, "nope"))
    assert missing.error


def test_item_properties(indicator):
    props = "org.freedesktop.DBus.Properties"
    every = dispatch(indicator, si.ITEM_PATH, props, "GetAll", "(s)", (si.ITEM_INTERFACE,)).value.unpack()[0]
    assert every["Menu"] == si.MENU_PATH and every["ItemIsMenu"] is True
    assert every["Status"] == "Active" and every["Category"] == "ApplicationStatus"
    assert every["ToolTip"][2].startswith("Agent controlling Calc")
    tooltip = dispatch(indicator, si.ITEM_PATH, props, "Get", "(ss)", (si.ITEM_INTERFACE, "Title")).value
    assert tooltip.unpack()[0].startswith("Agent controlling")
    menu_version = dispatch(indicator, si.MENU_PATH, props, "Get", "(ss)", (si.MENU_INTERFACE, "Version")).value
    assert menu_version.unpack() == (3,)
    assert dispatch(indicator, si.ITEM_PATH, props, "Get", "(ss)", (si.ITEM_INTERFACE, "Nope")).error


def test_item_activation_methods_are_inert(indicator, stops):
    for method in ("Activate", "SecondaryActivate", "ContextMenu"):
        assert dispatch(indicator, si.ITEM_PATH, si.ITEM_INTERFACE, method, "(ii)", (0, 0)).value.unpack() == ()
    assert dispatch(indicator, si.ITEM_PATH, si.ITEM_INTERFACE, "Scroll", "(is)", (1, "vertical")).error is None
    assert stops == []


def test_lifecycle_registers_with_watcher_and_cleans_up(stops):
    bus = FakeBus()
    indicator = si.StatusIndicator(bus, INFO, lambda: stops.append(True))
    with indicator:
        assert {path for path, _name, _m in bus.objects.values()} == {si.ITEM_PATH, si.MENU_PATH}
        name = bus.methods("RequestName")[0][2][0]
        assert name.startswith("org.kde.StatusNotifierItem-")
        assert bus.methods("RegisterStatusNotifierItem")[0][2] == (name,)
        assert indicator.shown
    assert bus.objects == {} and bus.subscriptions == {}
    assert bus.methods("ReleaseName")[0][2] == (name,)
    assert not indicator.shown
    indicator.close()  # idempotent
    assert len(bus.methods("ReleaseName")) == 1


def test_missing_watcher_is_silent_and_late_watcher_registers():
    bus = FakeBus(watcher=False)
    with si.StatusIndicator(bus, INFO, lambda: None) as indicator:
        assert not indicator.shown
        bus.watcher = True
        bus.emit_watcher(":1.99")
        assert indicator.shown
        bus.emit_watcher("")
        assert not indicator.shown


def test_close_on_closed_bus_skips_release():
    bus = FakeBus()
    indicator = si.StatusIndicator(bus, INFO, lambda: None).__enter__()
    bus.closed = True
    indicator.close()
    assert bus.methods("ReleaseName") == []


def test_attach_indicator_falls_back_when_export_fails():
    stack = ExitStack()
    description = {"session_id": "b" * 16, "title": "T", "application": "A"}
    assert si.attach_indicator(stack, FakeBus(register_fails=True), description, lambda: None) is False
    stack.close()


def test_attach_indicator_closes_with_grant():
    bus = FakeBus()
    description = {"session_id": "b" * 16, "title": "T", "application": "A"}
    with ExitStack() as stack:
        assert si.attach_indicator(stack, bus, description, lambda: None) is True
        assert len(bus.objects) == 2
    assert bus.objects == {}


def test_attach_indicator_without_watcher_reports_false():
    bus = FakeBus(watcher=False)
    description = {"session_id": "b" * 16, "title": "T", "application": "A"}
    with ExitStack() as stack:
        assert si.attach_indicator(stack, bus, description, lambda: None) is False
        assert len(bus.objects) == 2  # stays exported, so a watcher that appears later can show it


def test_registration_keeps_serving_while_a_strict_watcher_reads_the_item():
    """The watcher may read our properties before answering; a blocking call would deadlock."""
    bus = FakeBus(strict=True)
    with si.StatusIndicator(bus, INFO, lambda: None) as indicator:
        assert indicator.shown
        assert bus.watcher_saw is not None and bus.watcher_saw.error is None
        assert bus.watcher_saw.value.unpack()[0]["Title"].startswith("Agent controlling")


def test_registration_gives_up_after_its_deadline(monkeypatch):
    bus = FakeBus()
    bus.call = lambda *args: None  # never answers
    monkeypatch.setattr(si, "REGISTER_TIMEOUT_MS", 50)
    with si.StatusIndicator(bus, INFO, lambda: None) as indicator:
        assert not indicator.shown


def test_unexpected_stop_error_is_returned_not_raised():
    def broken():
        raise ValueError("odd")

    indicator = si.StatusIndicator(FakeBus(), INFO, broken)
    invocation = dispatch(indicator, si.MENU_PATH, si.MENU_INTERFACE, "Event", "(isvu)",
                          (si.STOP_ITEM, "clicked", GLib.Variant("s", ""), 0))
    assert invocation.error and invocation.error[0].endswith("StopFailed")


def test_attach_indicator_never_breaks_select():
    description = {"session_id": "b" * 16, "title": "T", "application": "A"}
    with ExitStack() as stack:
        assert si.attach_indicator(stack, object(), description, lambda: None) is False
