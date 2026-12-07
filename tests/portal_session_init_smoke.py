"""Verify that the public desktop portal can prepare and close a session."""

from gi.repository import GLib

from desktop_control.portal import CAST, REMOTE, ControlSession, DesktopPortal, token


portal = DesktopPortal()
created = portal.request(
    REMOTE, "CreateSession", "(a{sv})",
    options={"session_handle_token": GLib.Variant("s", token())},
)
with ControlSession(portal.bus, created["session_handle"]) as session:
    portal.request(
        REMOTE, "SelectDevices", "(oa{sv})", session.path, options={"types": GLib.Variant("u", 1)}
    )
    portal.request(
        CAST, "SelectSources", "(oa{sv})", session.path, options={"types": GLib.Variant("u", 2)}
    )
print("PASS: public portal accepted CreateSession, SelectDevices, SelectSources and Close")
