import pytest

from desktop_control import key_policy as kp


@pytest.mark.parametrize("combo", [
    "ctrl+alt+t", "ctrl+alt+delete", "ctrl+alt+f2", "ctrl+alt+left", "ctrl+shift+alt+r", "alt+tab",
    "alt+f2", "alt+f4", "alt+space", "alt+escape", "shift+alt+tab", "alt+f10",
])
def test_desktop_level_chords_are_refused_statically(combo):
    with pytest.raises(ValueError, match="desktop shortcut"):
        kp.check_not_desktop_shortcut(combo, frozenset())


@pytest.mark.parametrize("combo", ["escape", "ctrl+a", "alt+f", "shift+tab", "ctrl+shift+z", "f2", "return"])
def test_application_keys_pass(combo):
    kp.check_not_desktop_shortcut(combo, frozenset())


def test_configured_desktop_bindings_are_refused():
    shortcuts = kp.parse_accelerators(["F12", "<Primary><Shift>e", "<Super>l", "", "disabled", "<Alt>F7"])
    assert (frozenset(), "f12") in shortcuts
    assert (frozenset({"ctrl", "shift"}), "e") in shortcuts
    with pytest.raises(ValueError, match="desktop shortcut"):
        kp.check_not_desktop_shortcut("f12", shortcuts)
    with pytest.raises(ValueError, match="desktop shortcut"):
        kp.check_not_desktop_shortcut("shift+ctrl+e", shortcuts)
    kp.check_not_desktop_shortcut("ctrl+e", shortcuts)


def test_accelerator_names_are_normalised():
    found = kp.parse_accelerators(["<Control>Page_Down", "<Ctrl>Return", "<Shift>ISO_Left_Tab", "<Alt>KP_1"])
    assert (frozenset({"ctrl"}), "pagedown") in found
    assert (frozenset({"ctrl"}), "return") in found
    assert (frozenset({"shift"}), "tab") in found


class FakeSettings:
    def __init__(self, values):
        self.values = values

    def list_keys(self):
        return list(self.values)

    def get_value(self, key):
        return FakeVariant(self.values[key])


class FakeVariant:
    def __init__(self, value):
        self.value = value

    def unpack(self):
        return self.value


def test_desktop_shortcuts_reads_every_binding_and_custom_ones():
    stores = {
        "org.gnome.desktop.wm.keybindings": FakeSettings({"close": ["<Alt>F4"], "flag": True}),
        "org.gnome.settings-daemon.plugins.media-keys": FakeSettings(
            {"terminal": ["<Primary><Alt>t"], "custom-keybindings": ["/c/custom0/"]}),
    }
    custom = {"/c/custom0/": FakeSettings({"binding": "F9", "command": "x"})}

    def load(schema, path=None):
        return custom.get(path) if path else stores.get(schema)

    found = kp.desktop_shortcuts(load)
    assert (frozenset(), "f9") in found
    assert (frozenset({"alt"}), "f4") in found


def test_desktop_shortcuts_survives_missing_schemas():
    def load(schema, path=None):
        raise RuntimeError("no schema")

    assert kp.desktop_shortcuts(load) == frozenset()
