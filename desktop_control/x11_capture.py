"""Capture one X11 client window's own pixels through libX11 (ctypes, no extra dependencies).

Only the window's own drawable is read (XGetImage on the client window), never the root window, so
the image cannot contain other windows. That holds only under a compositing manager, which keeps
every window's contents in its own off-screen pixmap; without one, covered parts of a window would
show whatever lies on top, so capture is refused.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

GEOMETRY_TOLERANCE = 8
MAX_WINDOWS = 4096
_IS_VIEWABLE = 2
_Z_PIXMAP = 2
_LSB_FIRST = 0
_ALL_PLANES = ctypes.c_ulong(~0 & ((1 << (8 * ctypes.sizeof(ctypes.c_ulong))) - 1))


class X11Error(RuntimeError):
    """The approved window cannot be captured directly on X11; the message is shown to the agent."""


@dataclass(frozen=True)
class ClientWindow:
    xid: int
    pid: int | None
    title: str
    geometry: tuple[int, int, int, int]  # x, y, width, height in root coordinates


# -- pure helpers ----------------------------------------------------------------------------

def match_window(candidates: Sequence[ClientWindow], *, pid: int, title: str, sole_window: bool,
                 extents: tuple[int, int, int, int] | None = None) -> ClientWindow:
    """Pick the one X11 window of the approved process that is the approved window, or fail."""
    owned = [window for window in candidates if window.pid == pid]
    if not owned:
        raise X11Error(f"No X11 window belongs to the approved application (pid {pid}); "
                       "sandboxed (Flatpak/Snap) and native Wayland apps cannot be captured this way")
    titled = [window for window in owned if window.title == title]
    if len(titled) > 1 and extents is not None:
        titled = [window for window in titled if _near(window.geometry, extents)]
    if len(titled) == 1:
        return titled[0]
    if len(titled) > 1:
        raise X11Error(f"Several X11 windows of the application are titled {title!r}; cannot tell which one "
                       "is approved. Close the duplicates and try again")
    if sole_window and len(owned) == 1:
        return owned[0]
    raise X11Error(f"Cannot find the approved window's X11 window (title {title!r})")


def _near(geometry: tuple[int, int, int, int], extents: tuple[int, int, int, int]) -> bool:
    return all(abs(a - b) <= GEOMETRY_TOLERANCE for a, b in zip(geometry, extents, strict=True))


def crop_box(width: int, height: int, frame_extents: Sequence[int] | None) -> tuple[int, int, int, int]:
    """Drop client-side shadows (_GTK_FRAME_EXTENTS: left, right, top, bottom). Returns x, y, w, h."""
    if frame_extents is None or len(frame_extents) != 4:
        return 0, 0, width, height
    left, right, top, bottom = frame_extents
    inner_width, inner_height = width - left - right, height - top - bottom
    if min(left, right, top, bottom) < 0 or inner_width <= 0 or inner_height <= 0:
        return 0, 0, width, height
    return left, top, inner_width, inner_height


def bgra_to_rgba(data: bytes, *, opaque: bool) -> bytes:
    """Convert little-endian 32-bit X pixels (B, G, R, A/unused) to RGBA."""
    output = bytearray(data)
    output[0::4], output[2::4] = data[2::4], data[0::4]
    if opaque:
        output[3::4] = b"\xff" * (len(data) // 4)
    return bytes(output)


# -- libX11 ----------------------------------------------------------------------------------

class _XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
                ("format", ctypes.c_int), ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
                ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int),
                ("depth", ctypes.c_int), ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int),
                ("red_mask", ctypes.c_ulong), ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong)]


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _library() -> ctypes.CDLL:
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    try:
        lib = ctypes.CDLL(name)
    except OSError as error:
        raise X11Error("libX11 is not available") from error
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XInternAtom.restype = ctypes.c_ulong
    lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.XGetSelectionOwner.restype = ctypes.c_ulong
    lib.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XGetWindowProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes)]
    lib.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong)]
    lib.XGetImage.restype = ctypes.POINTER(_XImage)
    lib.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                              ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
    lib.XDestroyImage.argtypes = [ctypes.POINTER(_XImage)]
    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    return lib


class _Display:
    """One short-lived X connection. X protocol errors are recorded instead of exiting the process."""

    def __init__(self, lib: ctypes.CDLL, handle: int):
        self.lib, self.handle, self.errors = lib, handle, 0

    def atom(self, name: str) -> int:
        return self.lib.XInternAtom(self.handle, name.encode(), 0)

    def property(self, window: int, name: str, kind: str, limit: int = MAX_WINDOWS) -> tuple[int, bytes] | None:
        """Return (format, raw items) of a window property, or None when it is absent."""
        actual, fmt, count, after, data = (ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(),
                                           ctypes.c_void_p())
        status = self.lib.XGetWindowProperty(self.handle, window, self.atom(name), 0, limit, 0, self.atom(kind),
                                             ctypes.byref(actual), ctypes.byref(fmt), ctypes.byref(count),
                                             ctypes.byref(after), ctypes.byref(data))
        if status != 0 or not data.value:
            return None
        try:
            if actual.value == 0 or fmt.value == 0:
                return None
            unit = ctypes.sizeof(ctypes.c_long) if fmt.value == 32 else fmt.value // 8
            return fmt.value, ctypes.string_at(data.value, count.value * unit)
        finally:
            self.lib.XFree(data)

    def cardinals(self, window: int, name: str, kind: str = "CARDINAL") -> list[int]:
        found = self.property(window, name, kind)
        if found is None or found[0] != 32:
            return []
        raw, size = found[1], ctypes.sizeof(ctypes.c_ulong)
        return [int.from_bytes(raw[i:i + size], "little") for i in range(0, len(raw), size)]

    def title(self, window: int) -> str:
        found = self.property(window, "_NET_WM_NAME", "UTF8_STRING", 1024)
        if found is not None:
            return found[1].decode("utf-8", "replace")
        found = self.property(window, "WM_NAME", "STRING", 1024)
        return found[1].decode("latin-1") if found is not None else ""

    def attributes(self, window: int) -> _XWindowAttributes:
        attributes = _XWindowAttributes()
        if not self.lib.XGetWindowAttributes(self.handle, window, ctypes.byref(attributes)) or self.sync():
            raise X11Error("The approved window disappeared")
        return attributes

    def origin(self, window: int) -> tuple[int, int]:
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        root = self.lib.XDefaultRootWindow(self.handle)
        self.lib.XTranslateCoordinates(self.handle, window, root, 0, 0, ctypes.byref(x), ctypes.byref(y), ctypes.byref(child))
        return x.value, y.value

    def sync(self) -> int:
        """Flush requests; return how many X errors arrived since the last call."""
        self.lib.XSync(self.handle, 0)
        errors, self.errors = self.errors, 0
        return errors


@contextmanager
def open_display(lib: ctypes.CDLL | None = None) -> Iterator[_Display]:
    lib = lib or _library()
    handle = lib.XOpenDisplay(None)
    if not handle:
        raise X11Error("Cannot open the X11 display (DISPLAY)")
    display = _Display(lib, handle)

    def record(_display: int, _event: int) -> int:
        display.errors += 1
        return 0

    handler = _ERROR_HANDLER(record)
    previous = lib.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
    try:
        yield display
    finally:
        lib.XSync(handle, 0)
        lib.XSetErrorHandler(previous)
        lib.XCloseDisplay(handle)


def client_windows(display: _Display) -> list[ClientWindow]:
    root = display.lib.XDefaultRootWindow(display.handle)
    windows = []
    for xid in display.cardinals(root, "_NET_CLIENT_LIST", "WINDOW"):
        pids = display.cardinals(xid, "_NET_WM_PID")
        try:
            attributes = display.attributes(xid)
        except X11Error:
            continue  # The window closed while we listed it.
        windows.append(ClientWindow(xid=xid, pid=pids[0] if pids else None, title=display.title(xid),
                                    geometry=(*display.origin(xid), attributes.width, attributes.height)))
    return windows


def require_compositor(display: _Display) -> None:
    screen = display.lib.XDefaultScreen(display.handle)
    if not display.lib.XGetSelectionOwner(display.handle, display.atom(f"_NET_WM_CM_S{screen}")):
        raise X11Error("No compositing manager is running, so a window capture could include other windows; refused")


def require_redirected(display: _Display, xid: int) -> None:
    """Refuse windows a compositor may unredirect (full screen, or asking to bypass compositing).

    An unredirected window is drawn straight to the screen, so XGetImage would read screen pixels,
    which can include notifications or other windows on top of it.
    """
    if display.atom("_NET_WM_STATE_FULLSCREEN") in display.cardinals(xid, "_NET_WM_STATE", "ATOM"):
        raise X11Error("The approved window is full screen, where the compositor may draw it directly and "
                       "other windows could appear in the capture; ask the user to leave full screen")
    if display.cardinals(xid, "_NET_WM_BYPASS_COMPOSITOR")[:1] == [1]:
        raise X11Error("The approved window asks to bypass the compositor, so a capture could include other "
                       "windows; refused")


def require_on_screen(display: _Display, xid: int, box: tuple[int, int, int, int],
                      screen: tuple[int, int]) -> None:
    """XGetImage fails (BadMatch) for any part of a window outside the screen; say so clearly."""
    origin_x, origin_y = display.origin(xid)
    x, y, width, height = box
    left, top = origin_x + x, origin_y + y
    if left < 0 or top < 0 or left + width > screen[0] or top + height > screen[1]:
        raise X11Error("The approved window is partly off screen; ask the user to move it fully onto the screen")


def grab(display: _Display, xid: int) -> tuple[bytes, int, int]:
    """Read the window's own pixels as RGBA, without client-side shadows."""
    attributes = display.attributes(xid)
    if attributes.map_state != _IS_VIEWABLE:
        raise X11Error("The approved window is minimized or hidden; ask the user to restore it")
    require_redirected(display, xid)
    x, y, width, height = crop_box(attributes.width, attributes.height, display.cardinals(xid, "_GTK_FRAME_EXTENTS") or None)
    root = display.attributes(display.lib.XDefaultRootWindow(display.handle))
    require_on_screen(display, xid, (x, y, width, height), (root.width, root.height))
    image = display.lib.XGetImage(display.handle, xid, x, y, width, height, _ALL_PLANES, _Z_PIXMAP)
    if display.sync() or not image:
        raise X11Error("The X server refused to read the approved window's pixels")
    try:
        info = image.contents
        if info.bits_per_pixel != 32 or info.byte_order != _LSB_FIRST or info.red_mask != 0xFF0000:
            raise X11Error(f"Unsupported X11 pixel format ({info.bits_per_pixel} bpp, depth {info.depth})")
        stride, row = info.bytes_per_line, info.width * 4
        raw = ctypes.string_at(info.data, stride * info.height)
        pixels = raw if stride == row else b"".join(raw[i * stride:i * stride + row] for i in range(info.height))
        return bgra_to_rgba(pixels, opaque=info.depth != 32), info.width, info.height
    finally:
        display.lib.XDestroyImage(image)


def capture_client(*, pid: int, title: str, sole_window: bool,
                   extents: tuple[int, int, int, int] | None = None) -> tuple[bytes, int, int]:
    """Find the approved window among X11 client windows and return its RGBA pixels."""
    with open_display() as display:
        require_compositor(display)
        window = match_window(client_windows(display), pid=pid, title=title, sole_window=sole_window, extents=extents)
        return grab(display, window.xid)
