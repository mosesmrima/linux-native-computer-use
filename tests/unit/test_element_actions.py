import pytest

from fake_atspi import Node, R, S, SelectionIface, ValueIface

from desktop_control import element_actions as ea

BASE = (S.SENSITIVE, S.SHOWING)


def noop():
    pass


def test_insensitive_elements_offer_nothing():
    assert ea.native_actions(Node(R.PUSH_BUTTON, "Go", states=(), actions=("click",))) == frozenset()


def test_detects_actions_by_role_state_and_interface():
    assert ea.native_actions(Node(R.MENU_ITEM, "Open", actions=("click",))) == {"click"}
    switch = Node(R.CHECK_BOX, "Wi-Fi", states=(*BASE, S.CHECKABLE), actions=("toggle",))
    assert ea.native_actions(switch) == {"toggle", "check", "uncheck"}
    radio = Node(R.RADIO_BUTTON, "Small", actions=("click",))
    assert ea.native_actions(radio) == {"click", "check"}
    expander = Node(R.PUSH_BUTTON, "Advanced", states=(*BASE, S.EXPANDABLE), actions=("activate",))
    assert ea.native_actions(expander) == {"click", "expand", "collapse"}
    assert ea.native_actions(Node(R.PAGE_TAB_LIST, selection=True)) == {"select_option"}
    assert ea.native_actions(Node(R.SLIDER, "Volume", value=ValueIface(0, 100, 0))) == {"set_value"}
    bar = Node(R.SCROLL_BAR, states=(*BASE, S.VERTICAL), value=ValueIface(0, 100, 0))
    assert ea.native_actions(Node(R.SCROLL_PANE, children=[bar])) == {"scroll"}
    # No handle for a scroll that can never work: a pane without scroll bars, a bar without a value.
    assert ea.native_actions(Node(R.SCROLL_PANE)) == frozenset()
    assert ea.native_actions(Node(R.SCROLL_BAR, states=(*BASE, S.VERTICAL))) == frozenset()
    # A checkbox without any AT-SPI action (GTK 4 CheckButton) cannot be toggled semantically.
    assert ea.native_actions(Node(R.CHECK_BOX, "Feature", states=(*BASE, S.CHECKABLE))) == frozenset()


def test_selectable_item_needs_a_selection_parent():
    tab = Node(R.PAGE_TAB, "Network", states=(*BASE, S.SELECTABLE))
    Node(R.PAGE_TAB_LIST, selection=True, children=[Node(R.PAGE_TAB, "General"), tab])
    assert "select_option" in ea.native_actions(tab)
    orphan = Node(R.PAGE_TAB, "Lonely", states=(*BASE, S.SELECTABLE))
    assert "select_option" not in ea.native_actions(orphan)


def test_public_actions_use_command_names():
    assert ea.public_actions(frozenset({"button", "click", "select_option"})) == ["press", "click", "select-option"]


def test_check_is_idempotent_and_toggle_flips():
    switch = Node(R.CHECK_BOX, "Wi-Fi", states=(*BASE, S.CHECKABLE), actions=("toggle",))
    assert ea.perform_native(switch, "check", {}, noop) == {"accepted": True, "changed": True}
    assert ea.perform_native(switch, "check", {}, noop) == {"accepted": True, "changed": False}
    assert ea.perform_native(switch, "uncheck", {}, noop)["changed"] is True
    ea.perform_native(switch, "toggle", {}, noop)
    assert switch.state_set.contains(S.CHECKED)


def test_expand_collapse_use_expanded_state():
    node = Node(R.PUSH_BUTTON, "Advanced", states=(*BASE, S.EXPANDABLE), actions=("activate",))
    assert ea.perform_native(node, "collapse", {}, noop)["changed"] is False
    assert ea.perform_native(node, "expand", {}, noop)["changed"] is True
    assert node.state_set.contains(S.EXPANDED)


def test_click_checks_authority_before_acting():
    node = Node(R.MENU_ITEM, "Quit", actions=("click",))

    def revoked():
        raise PermissionError("revoked")

    with pytest.raises(PermissionError):
        ea.perform_native(node, "click", {}, revoked)
    assert node.action.done == []


def test_select_option_by_exact_unique_name():
    tabs = Node(R.PAGE_TAB_LIST, selection=True,
                children=[Node(R.PAGE_TAB, "General"), Node(R.PAGE_TAB, "Network")])
    assert ea.perform_native(tabs, "select_option", {"value": "Network"}, noop) == {"accepted": True}
    assert tabs.selection.selected == [1]
    with pytest.raises(LookupError, match="exactly one"):
        ea.perform_native(tabs, "select_option", {"value": "Net"}, noop)
    with pytest.raises(ValueError):
        ea.perform_native(tabs, "select_option", {"value": "x" * 300}, noop)


def test_select_option_in_gtk3_combo_menu():
    menu = Node(R.MENU, children=[Node(R.MENU_ITEM, "Red"), Node(R.MENU_ITEM, "Blue")])
    combo = Node(R.COMBO_BOX, "Red", selection=True, children=[menu])
    ea.perform_native(combo, "select_option", {"value": "Blue"}, noop)
    assert combo.selection.selected == [1]


def test_select_item_itself():
    item = Node(R.LIST_ITEM, "Row 3", states=(*BASE, S.SELECTABLE))
    rows = Node(R.LIST, selection=True, children=[Node(R.LIST_ITEM, "Row 2"), item])
    ea.perform_native(item, "select_option", {"value": None}, noop)
    assert rows.selection.selected == [1]
    with pytest.raises(LookupError):
        ea.perform_native(Node(R.LIST_ITEM, "x"), "select_option", {"value": None}, noop)


def test_set_value_enforces_range():
    slider = Node(R.SLIDER, "Volume", value=ValueIface(0, 100, 0))
    assert ea.perform_native(slider, "set_value", {"value": 40}, noop) == {"accepted": True, "value": 40.0}
    with pytest.raises(ValueError, match="between"):
        ea.perform_native(slider, "set_value", {"value": 101}, noop)


def test_scroll_moves_the_matching_scroll_bar():
    vertical = Node(R.SCROLL_BAR, states=(*BASE, S.VERTICAL), value=ValueIface(0, 1000, 0, step=10))
    pane = Node(R.SCROLL_PANE, children=[vertical])
    assert ea.perform_native(pane, "scroll", {"direction": "down", "amount": 3}, noop) == {"accepted": True, "moved": True}
    assert vertical.value.now == 30
    assert ea.perform_native(pane, "scroll", {"direction": "up", "amount": 50}, noop)["moved"] is True
    assert vertical.value.now == 0
    assert ea.perform_native(pane, "scroll", {"direction": "up", "amount": 1}, noop)["moved"] is False
    with pytest.raises(LookupError, match="left"):
        ea.perform_native(pane, "scroll", {"direction": "left", "amount": 1}, noop)
    with pytest.raises(ValueError):
        ea.perform_native(pane, "scroll", {"direction": "down", "amount": 0}, noop)


def test_clear_empties_editable_text():
    field = Node(R.ENTRY, "Name", states=(*BASE, S.EDITABLE), text="hello")
    assert ea.perform_native(field, "clear", {}, noop) == {"accepted": True}
    assert field.text == ""
    with pytest.raises(LookupError):
        ea.perform_native(Node(R.LABEL, "x"), "clear", {}, noop)


def test_unknown_action():
    with pytest.raises(LookupError):
        ea.perform_native(Node(R.LABEL), "launch", {}, noop)


def test_selection_iface_rejection_is_reported():
    class Refusing(SelectionIface):
        def select_child(self, index):
            return False

    tabs = Node(R.PAGE_TAB_LIST, children=[Node(R.PAGE_TAB, "General")])
    tabs.selection = Refusing()
    with pytest.raises(RuntimeError):
        ea.perform_native(tabs, "select_option", {"value": "General"}, noop)


def test_unnamable_action_does_not_break_observe_or_shift_indices():
    from gi.repository import GLib

    from desktop_control import element_actions

    class Action:
        def get_n_actions(self):
            return 2

        def get_action_name(self, index):
            if index == 0:
                raise GLib.Error("No action with index 0")
            return "Click"

    node = type("Node", (), {"get_action_iface": lambda self: Action()})()
    assert element_actions.action_names(node) == ("", "click")
