"""Minimal stand-ins for Atspi.Accessible nodes, enough for the scoped action code."""

from __future__ import annotations

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

S = Atspi.StateType
R = Atspi.Role
PROVIDER = ":1.42"


class States:
    def __init__(self, states):
        self.states = set(states)

    def contains(self, state):
        return state in self.states


class App:
    def __init__(self, bus_name=PROVIDER):
        self.bus_name = bus_name


class ActionIface:
    def __init__(self, node, names):
        self.node, self.names, self.done = node, list(names), []

    def get_n_actions(self):
        return len(self.names)

    def get_action_name(self, index):
        return self.names[index]

    def do_action(self, index):
        self.done.append(self.names[index])
        self.node.on_action(self.names[index])
        return True


class ValueIface:
    def __init__(self, low, high, now, step=0.0):
        self.low, self.high, self.now, self.step = low, high, now, step

    def get_minimum_value(self):
        return self.low

    def get_maximum_value(self):
        return self.high

    def get_current_value(self):
        return self.now

    def get_minimum_increment(self):
        return self.step

    def set_current_value(self, value):
        self.now = value
        return True


class SelectionIface:
    def __init__(self):
        self.selected = []

    def select_child(self, index):
        self.selected.append(index)
        return True


class EditIface:
    def __init__(self, node):
        self.node = node

    def set_text_contents(self, value):
        self.node.text = value
        return True


class TextIface:
    def __init__(self, node):
        self.node = node

    def get_character_count(self):
        return len(self.node.text)


class Node:
    def __init__(self, role, name="", *, states=(S.SENSITIVE, S.SHOWING), actions=(), children=(),
                 path=None, value=None, selection=False, text=None, provider=PROVIDER, attributes=None):
        self.role, self.name, self.state_set = role, name, States(states)
        self.children = list(children)
        self.parent = None
        for index, child in enumerate(self.children):
            child.parent, child.index = self, index
        self.index = 0
        self.path = path or f"/org/a11y/{id(self)}"
        self.app = App(provider)
        self.action = ActionIface(self, actions) if actions else None
        self.value = value
        self.selection = SelectionIface() if selection else None
        self.text = text
        self.attributes = attributes or {}

    # Atspi.Accessible API used by the code under test
    def get_role(self):
        return self.role

    def get_role_name(self):
        return self.role.value_nick.replace("-", " ")

    def get_name(self):
        return self.name

    def get_state_set(self):
        return self.state_set

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, index):
        return self.children[index]

    def get_parent(self):
        return self.parent

    def get_index_in_parent(self):
        return self.index

    def get_action_iface(self):
        return self.action

    def get_value_iface(self):
        return self.value

    def get_selection_iface(self):
        return self.selection

    def get_editable_text_iface(self):
        return EditIface(self) if self.text is not None and S.EDITABLE in self.state_set.states else None

    def get_text_iface(self):
        return TextIface(self) if self.text is not None else None

    def get_attributes(self):
        return self.attributes

    def get_process_id(self):
        return 4242

    def get_toolkit_name(self):
        return "GTK"

    def clear_cache_single(self):
        pass

    def on_action(self, name):
        states = self.state_set.states
        if name in ("toggle", "click") and S.CHECKABLE in states:
            states.symmetric_difference_update({S.CHECKED})
        if name in ("activate", "expand or contract") and S.EXPANDABLE in states:
            states.symmetric_difference_update({S.EXPANDED})


def install_text(monkeypatch):
    """Route Atspi.Text.get_text through the fake text interface."""
    monkeypatch.setattr(Atspi.Text, "get_text", lambda iface, start, end: iface.node.text[start:end])
