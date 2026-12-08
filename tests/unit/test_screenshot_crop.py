"""Wayland window screenshots without the native crop helper (the shipped kit has none).

GNOME's ScreenCast window stream delivers a monitor-sized buffer: the window (with its shadow) and
fully transparent pixels around it, plus crop metadata that raw video filters drop. Found by
tests/e2e_wayland.sh: screenshots came back 1280x800 with a 420x640 window in one corner.
"""

from types import SimpleNamespace

import pytest

from desktop_control import window_screenshot
from desktop_control.window_screenshot import PortalCapture, crop_to_content
from desktop_control.window_session import SessionError

CLEAR, SHADOW, OPAQUE = b"\0\0\0\0", b"\0\0\0\x40", b"\x10\x20\x30\xff"


def image(rows: list[str]) -> tuple[bytes, int, int]:
    """'.' transparent, 's' shadow, '#' window."""
    pixel = {".": CLEAR, "s": SHADOW, "#": OPAQUE}
    return b"".join(pixel[ch] for row in rows for ch in row), len(rows[0]), len(rows)


def test_crop_keeps_only_the_visible_window_and_its_shadow():
    rgba, width, height = image(["......",
                                 "..ss..",
                                 "..s##.",
                                 "...##.",
                                 "......"])
    cropped, w, h = crop_to_content(rgba, width, height)
    assert (w, h) == (3, 3)
    assert cropped == image(["ss.", "s##", ".##"])[0]


def test_crop_leaves_a_frame_without_transparent_margins_alone():
    rgba, width, height = image(["##", "##"])
    assert crop_to_content(rgba, width, height) == (rgba, 2, 2)


def test_crop_refuses_an_empty_frame():
    rgba, width, height = image(["...", "..."])
    with pytest.raises(RuntimeError, match="no visible pixels"):
        crop_to_content(rgba, width, height)


def test_crop_rejects_a_short_buffer():
    with pytest.raises(ValueError, match="size"):
        crop_to_content(b"\0" * 7, 2, 1)


class FakeSession:
    closed = False
    grant = {"restore_token": None}

    def require_stream(self, *, source_type):
        return 5, {"source_type": source_type, "size": (6, 5)}


def test_portal_fallback_reads_raw_pixels_and_crops_them(monkeypatch):
    seen = []

    def helper_missing(_session, _stream):
        raise RuntimeError("Build the window capture helper with make window-capture")

    def raw(_session, stream):
        seen.append(stream[1])
        rgba, width, height = image(["......", "..##..", "..##..", "......", "......"])
        return rgba, (width, height)

    monkeypatch.setattr(window_screenshot, "encode_png", lambda rgba, w, h: (b"png:" + bytes([w, h]), w, h))
    factory = lambda: SimpleNamespace(start_capture=lambda **_kw: FakeSession())  # noqa: E731
    portal = PortalCapture(factory, capture=helper_missing, capture_raw=raw)
    assert portal.frame() == (b"png:\x02\x02", (2, 2))
    assert seen == [{"size": (6, 5)}]  # the plain stream: no window-helper metadata


def test_portal_fallback_empty_frame_is_a_session_error(monkeypatch):
    def helper_missing(_session, _stream):
        raise RuntimeError("Build the window capture helper with make window-capture")

    factory = lambda: SimpleNamespace(start_capture=lambda **_kw: FakeSession())  # noqa: E731
    portal = PortalCapture(factory, capture=helper_missing, capture_raw=lambda *_a: (CLEAR * 4, (2, 2)))
    with pytest.raises(SessionError, match="no visible pixels"):
        portal.frame()


def padded(rows: list[str], pad: int) -> tuple[bytes, int, int]:
    """Like image(), but every row is followed by pad bytes (a buffer whose stride exceeds width * 4)."""
    rgba, width, height = image(rows)
    stride = width * 4
    return b"".join(rgba[y * stride:(y + 1) * stride] + b"\xee" * pad for y in range(height)), width, height


def test_crop_honours_a_padded_row_stride():
    rgba, width, height = padded(["....", ".##.", "...."], pad=16)
    cropped, w, h = crop_to_content(rgba, width, height)
    assert (w, h) == (2, 1)
    assert cropped == OPAQUE * 2


def test_crop_repacks_a_padded_frame_without_margins():
    rgba, width, height = padded(["##", "##"], pad=8)
    assert crop_to_content(rgba, width, height) == (OPAQUE * 4, 2, 2)


def test_crop_rejects_a_buffer_that_is_not_whole_rows():
    with pytest.raises(ValueError, match="size"):
        crop_to_content(OPAQUE * 4 + b"\0", 2, 2)
