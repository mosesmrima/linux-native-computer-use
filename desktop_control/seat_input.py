"""Monitor-scoped native input transports. One portal session selects one transport."""

import os

from .portal import PortalError


class PortalInput:
    def __init__(self, session, stream):
        self.session = session
        self.node, self.metadata = stream

    def move(self, x, y):
        logical = self.metadata.get("logical_size", self.metadata.get("size"))
        if not logical:
            raise PortalError("The portal did not provide the logical monitor size")
        self.session.notify_input("NotifyPointerMotionAbsolute", "(oa{sv}udd)", self.node,
                                  x * logical[0], y * logical[1])

    def scroll(self, _dx, _dy):
        raise PortalError("Smooth scrolling requires the native EIS input module")

    def button(self, code, state):
        self.session.notify_input("NotifyPointerButton", "(oa{sv}iu)", code, state)

    def key_events(self, symbol, modifier_code):
        return [("NotifyKeyboardKeycode", modifier_code)] if modifier_code else [("NotifyKeyboardKeysym", symbol)]

    def key(self, method, code, state):
        self.session.notify_input(method, "(oa{sv}iu)", code, state)


class EisInput:
    def __init__(self, native, session, stream):
        self.native = native
        self.session = session
        self.mapping = stream[1].get("mapping_id")
        fd = session.connect_eis()
        try:
            self.sender = native.open(fd)
        finally:
            os.close(fd)
        session.on_close(self._retire)

    def _retire(self):
        self.sender = None

    def move(self, x, y):
        self.session._require_open()
        self.native.move_to(self.sender, self.mapping, x, y)

    def emit(self, action, x, y):
        self.session._require_open()
        self.native.emit(self.sender, action, x, y)

    def scroll(self, dx, dy):
        self.emit("scroll", dx, dy)
        self.emit("stop", bool(dx), bool(dy))

    def button(self, code, state):
        self.emit("button", code, state)

    def key_events(self, symbol, modifier_code):
        if modifier_code:
            return [("key", modifier_code)]
        self.session._require_open()
        code, shifted = self.native.resolve_key(self.sender, symbol)
        return [("key", 42), ("key", code)] if shifted else [("key", code)]

    def key(self, method, code, state):
        self.emit(method, code, state)


def input_for(session, stream, mode="auto"):
    if mode not in {"auto", "eis", "dbus"}:
        raise PortalError("Choose auto, eis or dbus for the input transport")
    if mode != "dbus":
        try:
            from . import _native_eis
        except ImportError as error:
            if mode == "eis":
                raise PortalError("Build make eis-input and install the libei runtime") from error
        else:
            return EisInput(_native_eis, session, stream)
    return PortalInput(session, stream)
