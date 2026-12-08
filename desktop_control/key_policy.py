"""Refuse key chords that the desktop, not the approved window, would act on.

On X11 a synthetic key goes through the X server and the compositor's global key grabs before it
reaches the focused window. A chord such as ctrl+alt+t (open a terminal), alt+tab (switch windows),
alt+f2 (run a command) or ctrl+alt+f3 (switch virtual terminal) would therefore act outside the
window the person approved, or run a program. We refuse such chords statically, and also refuse
any chord the person's GNOME settings bind to a desktop action or a custom command.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

Chord = tuple[frozenset[str], str]

_MODIFIERS = {"primary": "ctrl", "control": "ctrl", "ctrl": "ctrl", "alt": "alt", "shift": "shift",
              "super": "super", "meta": "super", "hyper": "super", "mod4": "super"}
_KEY_NAMES = {"page_down": "pagedown", "next": "pagedown", "page_up": "pageup", "prior": "pageup",
              "iso_left_tab": "tab", "kp_enter": "return", "esc": "escape"}
_ALNUM = re.compile(r"[a-z0-9]")
_SCHEMAS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings",
            "org.gnome.mutter.wayland.keybindings", "org.gnome.settings-daemon.plugins.media-keys")
_CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
_MAX_CUSTOM = 64


def split_combo(combo: str) -> Chord:
    *mods, key = combo.casefold().split("+")
    return frozenset(mods), key


def parse_accelerators(values: Iterable[Any]) -> frozenset[Chord]:
    """GTK accelerator strings such as ``<Primary><Alt>t`` as (modifiers, key) chords."""
    found = set()
    for value in values:
        if not isinstance(value, str) or not value or value == "disabled":
            continue
        mods = {_MODIFIERS.get(name.casefold(), name.casefold()) for name in re.findall(r"<([^>]+)>", value)}
        key = re.sub(r"<[^>]+>", "", value).casefold()
        if key:
            found.add((frozenset(mods), _KEY_NAMES.get(key, key)))
    return frozenset(found)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str)]
    return []


def _bindings(settings: Any) -> list[str]:
    values = []
    for key in settings.list_keys():
        if key not in ("custom-keybindings", "command", "name"):
            values.extend(_strings(settings.get_value(key).unpack()))
    return values


def desktop_shortcuts(load: Callable[..., Any]) -> frozenset[Chord]:
    """Every chord bound in GNOME's window-manager, shell and media-key settings, custom ones included.

    ``load(schema, path=None)`` returns a settings object or None. A schema that is missing or
    unreadable contributes nothing; the static rule in check_not_desktop_shortcut still applies.
    """
    values: list[str] = []
    for schema in _SCHEMAS:
        try:
            settings = load(schema)
            if settings is None:
                continue
            values.extend(_bindings(settings))
            if "custom-keybindings" in settings.list_keys():
                for path in _strings(settings.get_value("custom-keybindings").unpack())[:_MAX_CUSTOM]:
                    custom = load(_CUSTOM_SCHEMA, path)
                    if custom is not None:
                        values.extend(_strings(custom.get_value("binding").unpack()))
        except Exception:  # noqa: BLE001 - settings are advisory; the static rule still holds
            continue
    return parse_accelerators(values)


def gio_loader(schema: str, path: str | None = None) -> Any:
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    found = source.lookup(schema, True) if source is not None else None
    if found is None:
        return None
    return Gio.Settings.new_full(found, None, path)


def check_not_desktop_shortcut(combo: str, shortcuts: frozenset[Chord]) -> None:
    mods, key = split_combo(combo)
    global_chord = ({"ctrl", "alt"} <= mods) or ("alt" in mods and not _ALNUM.fullmatch(key))
    if global_chord or (mods, key) in shortcuts:
        raise ValueError(f"{combo} is a desktop shortcut that would act outside the selected window "
                         "(or run a program), so it is never sent. Use an element action, or ask the person")
