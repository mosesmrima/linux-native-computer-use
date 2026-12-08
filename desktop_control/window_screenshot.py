"""Storage, encoding and the portal backend behind ``linux-window screenshot``."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .portal import WINDOW, DesktopPortal, PortalError
from .window_session import SessionError

KEEP_SCREENSHOTS = 3
PORTAL_PROMPT_SECONDS = 45  # below the CLI's 60 s request timeout
PERSIST_WHILE_RUNNING = 1  # ScreenCast persist_mode: remember the choice while this session process runs
HELPER_MISSING = "window capture helper"
DECLINED_MARKERS = ("cancelled or denied", "timed out")  # PortalError texts from DesktopPortal.request


class ScreenshotStore:
    """A private directory holding the last few PNGs of one session; removed when it ends."""

    def __init__(self, directory: Path, *, keep: int = KEEP_SCREENSHOTS):
        self.directory, self.keep, self.counter = directory, keep, 0
        self.saved: list[Path] = []

    def _prepare(self) -> None:
        if self.directory.is_symlink():
            raise SessionError(f"Refusing to use {self.directory}: it is a symbolic link")
        self.directory.mkdir(mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SessionError(f"Refusing to use {self.directory}: it must be private to this user")

    def save(self, png: bytes) -> Path:
        self._prepare()
        self.counter += 1
        path = self.directory / f"window-{self.counter:04d}.png"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(png)
        self.saved = [*self.saved, path]
        for old in self.saved[:-self.keep]:
            old.unlink(missing_ok=True)
        self.saved = self.saved[-self.keep:]
        return path

    def close(self) -> None:
        if self.directory.is_dir() and not self.directory.is_symlink():
            shutil.rmtree(self.directory, ignore_errors=True)


def scaled_size(width: int, height: int, max_width: int | None) -> tuple[int, int]:
    if max_width is None or width <= max_width:
        return width, height
    return max_width, max(1, round(height * max_width / width))


def _pixbuf_to_png(pixbuf: Any, max_width: int | None) -> tuple[bytes, int, int]:
    from gi.repository import GdkPixbuf

    width, height = scaled_size(pixbuf.get_width(), pixbuf.get_height(), max_width)
    if (width, height) != (pixbuf.get_width(), pixbuf.get_height()):
        pixbuf = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    success, data = pixbuf.save_to_bufferv("png", [], [])
    if not success:
        raise SessionError("Could not encode the screenshot")
    return bytes(data), width, height


def encode_png(rgba: bytes, width: int, height: int, *, max_width: int | None = None) -> tuple[bytes, int, int]:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib

    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8,
                                             width, height, width * 4)
    return _pixbuf_to_png(pixbuf, max_width)


def rescale_png(png: bytes, *, max_width: int | None) -> tuple[bytes, int, int]:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(png)
    loader.close()
    return _pixbuf_to_png(loader.get_pixbuf(), max_width)


def _capture_png(session: Any, stream: Any) -> tuple[bytes, tuple[int, int]]:
    from .capture import capture_png

    return capture_png(session, stream)


class PortalCapture:
    """An xdg-desktop-portal ScreenCast window source kept open for the grant.

    The person picks the window in the desktop's own dialog once; later screenshots reuse the cast.
    If the desktop ends the cast, the restore token (kept in memory only) lets it reopen without a
    new prompt where the portal supports that.
    """

    def __init__(self, portal_factory: Callable[[], Any] = DesktopPortal,
                 capture: Callable[[Any, Any], tuple[bytes, tuple[int, int]]] = _capture_png):
        self.portal_factory, self.capture = portal_factory, capture
        self.session: Any = None
        self.restore_token: str | None = None
        self.declined = False

    def _session(self) -> Any:
        if self.session is not None and not self.session.closed:
            return self.session
        if self.declined:
            # Never re-prompt in the same grant: an agent must not wear the person down with dialogs.
            raise SessionError("The user declined (or did not answer) the window sharing dialog for this "
                               "session; screenshots via the portal stay off until a new select")
        try:
            return self._open()
        except PortalError as error:
            if any(marker in str(error) for marker in DECLINED_MARKERS):
                self.declined = True
            raise

    def _open(self) -> Any:
        self.session = self.portal_factory().start_capture(
            source_type=WINDOW, prompt_timeout=PORTAL_PROMPT_SECONDS,
            persist_mode=PERSIST_WHILE_RUNNING, restore_token=self.restore_token)
        self.restore_token = self.session.grant.get("restore_token") or self.restore_token
        return self.session

    def frame(self) -> tuple[bytes, tuple[int, int]]:
        try:
            session = self._session()
            stream = session.require_stream(source_type=WINDOW)
            try:
                return self.capture(session, stream)
            except RuntimeError as error:
                if HELPER_MISSING not in str(error):
                    raise
                # Without the native crop helper, read the plain frame (it may carry a little padding).
                node, metadata = stream
                return self.capture(session, (node, {k: v for k, v in metadata.items() if k != "source_type"}))
        except (PortalError, RuntimeError, OSError) as error:
            raise SessionError(str(error)) from error

    def close(self) -> None:
        session, self.session, self.restore_token = self.session, None, None
        if session is not None and not session.closed:
            try:
                session.close()
            except Exception:  # noqa: BLE001 - closing must never mask the grant's own shutdown
                pass
