import stat
from types import SimpleNamespace

import pytest

from desktop_control import window_ops

window_ops.load()  # register plugins in their declared order before importing one directly

from desktop_control import ops_screenshot, window_screenshot, x11_capture
from desktop_control.window_screenshot import PortalCapture, ScreenshotStore, encode_png, scaled_size
from desktop_control.window_session import SessionError
from desktop_control.x11_capture import ClientWindow, X11Error, bgra_to_rgba, crop_box, match_window


# -- storage ---------------------------------------------------------------------------------

def test_store_writes_private_files_and_keeps_only_the_last_few(tmp_path):
    store = ScreenshotStore(tmp_path / "shots", keep=2)
    paths = [store.save(b"png%d" % index) for index in range(4)]
    assert stat.S_IMODE((tmp_path / "shots").stat().st_mode) == 0o700
    for path in paths[2:]:
        assert path.read_bytes().startswith(b"png")
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not paths[0].exists() and not paths[1].exists()
    assert sorted(p.name for p in (tmp_path / "shots").iterdir()) == sorted(p.name for p in paths[2:])
    store.close()
    assert not (tmp_path / "shots").exists()


def test_store_refuses_a_symlinked_directory(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "shots").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(SessionError, match="Refusing"):
        ScreenshotStore(tmp_path / "shots").save(b"x")


# -- images ----------------------------------------------------------------------------------

@pytest.mark.parametrize(("size", "limit", "expected"), [
    ((800, 600), None, (800, 600)),
    ((800, 600), 1000, (800, 600)),
    ((800, 600), 400, (400, 300)),
    ((1001, 3), 10, (10, 1)),
])
def test_scaled_size(size, limit, expected):
    assert scaled_size(*size, limit) == expected


def test_encode_png_downscales():
    rgba = bytes([255, 0, 0, 255]) * (40 * 20)
    png, width, height = encode_png(rgba, 40, 20, max_width=10)
    assert png.startswith(b"\x89PNG") and (width, height) == (10, 5)


def test_bgra_to_rgba_swaps_channels_and_forces_opacity():
    assert bgra_to_rgba(bytes([1, 2, 3, 4]), opaque=False) == bytes([3, 2, 1, 4])
    assert bgra_to_rgba(bytes([1, 2, 3, 4, 5, 6, 7, 8]), opaque=True) == bytes([3, 2, 1, 255, 7, 6, 5, 255])


@pytest.mark.parametrize(("extents", "expected"), [
    (None, (0, 0, 100, 80)),
    ((10, 10, 5, 15), (10, 5, 80, 60)),
    ((60, 60, 0, 0), (0, 0, 100, 80)),  # nonsense extents are ignored
])
def test_crop_box(extents, expected):
    assert crop_box(100, 80, extents) == expected


# -- matching the approved window to its X11 window ------------------------------------------

def window(xid, pid, title, geometry=(0, 0, 100, 100)):
    return ClientWindow(xid=xid, pid=pid, title=title, geometry=geometry)


def test_match_window_by_pid_and_title():
    found = match_window([window(1, 7, "Calculator"), window(2, 8, "Calculator"), window(3, 7, "Prefs")],
                         pid=7, title="Calculator", sole_window=False)
    assert found.xid == 1


def test_match_window_rejects_ambiguity_and_other_processes():
    twins = [window(1, 7, "Calculator"), window(2, 7, "Calculator")]
    with pytest.raises(X11Error, match="Several"):
        match_window(twins, pid=7, title="Calculator", sole_window=False)
    with pytest.raises(X11Error, match="No X11 window"):
        match_window([window(1, 8, "Calculator")], pid=7, title="Calculator", sole_window=True)


def test_match_window_uses_geometry_to_separate_twins():
    twins = [window(1, 7, "Calculator", (0, 0, 300, 400)), window(2, 7, "Calculator", (500, 0, 300, 400))]
    found = match_window(twins, pid=7, title="Calculator", sole_window=False, extents=(501, 1, 300, 400))
    assert found.xid == 2


def test_match_window_accepts_a_retitled_sole_window_only():
    assert match_window([window(4, 7, "Other")], pid=7, title="Calculator", sole_window=True).xid == 4
    with pytest.raises(X11Error, match="Cannot find"):
        match_window([window(4, 7, "Other")], pid=7, title="Calculator", sole_window=False)


# -- portal backend --------------------------------------------------------------------------

class FakeSession:
    def __init__(self, metadata, token="tok"):
        self.closed = False
        self.grant = {"restore_token": token, "streams": [(5, metadata)]}

    def require_stream(self, *, source_type):
        assert source_type == window_screenshot.WINDOW
        return self.grant["streams"][0]

    def close(self):
        self.closed = True


def test_portal_capture_asks_once_and_restores_with_the_token_in_memory():
    calls = []

    def factory():
        return SimpleNamespace(start_capture=lambda **kw: calls.append(kw) or FakeSession({"source_type": 2}))

    portal = PortalCapture(factory, capture=lambda session, stream: (b"png", (3, 4)))
    assert portal.frame() == (b"png", (3, 4))
    assert portal.frame() == (b"png", (3, 4))
    assert len(calls) == 1 and calls[0]["persist_mode"] == 1 and calls[0]["restore_token"] is None
    portal.session.closed = True  # the desktop ended the cast
    portal.frame()
    assert len(calls) == 2 and calls[1]["restore_token"] == "tok"
    session = portal.session
    portal.close()
    assert session.closed and portal.restore_token is None


def test_portal_capture_falls_back_without_the_native_crop_helper():
    seen = []

    def capture(session, stream):
        seen.append(stream[1])
        raise RuntimeError("Build the window capture helper with make window-capture")

    def capture_raw(session, stream):
        seen.append(stream[1])
        return b"\1\2\3\xff", (1, 1)

    factory = lambda: SimpleNamespace(start_capture=lambda **kw: FakeSession({"source_type": 2, "size": (1, 1)}))  # noqa: E731
    png, size = PortalCapture(factory, capture=capture, capture_raw=capture_raw).frame()
    assert png.startswith(b"\x89PNG") and size == (1, 1)
    assert seen == [{"source_type": 2, "size": (1, 1)}, {"size": (1, 1)}]


def test_portal_errors_become_session_errors():
    def factory():
        raise window_screenshot.PortalError("Start cancelled or denied (1)")

    with pytest.raises(SessionError, match="cancelled"):
        PortalCapture(factory).frame()


# -- the operation ---------------------------------------------------------------------------

@pytest.mark.parametrize(("env", "expected"), [
    ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, ("portal",)),
    ({"XDG_SESSION_TYPE": "wayland"}, ("portal",)),
    ({"DISPLAY": ":1", "XDG_SESSION_TYPE": "x11"}, ("x11", "portal")),
    ({}, ()),
])
def test_backend_order(env, expected):
    assert ops_screenshot.backend_order("auto", env) == expected
    assert ops_screenshot.backend_order("x11", env) == ("x11",)


def test_operation_is_registered_with_strict_arguments():
    operation = window_ops.get("screenshot")
    assert not operation.mutating
    assert window_ops.validate(operation, {}) == {"max_width": None, "backend": "auto"}
    with pytest.raises(window_ops.OperationError, match="max_width must be int"):
        window_ops.validate(operation, {"max_width": "800"})
    with pytest.raises(window_ops.OperationError, match="backend must be one of"):
        window_ops.validate(operation, {"backend": "screen"})


class FakeGrant:
    def __init__(self, tmp_path):
        self.description = {"session_id": "a" * 16, "pid": 7}
        self.callbacks = []
        self.resources = SimpleNamespace(callback=self.callbacks.append)
        self.runtime = tmp_path


@pytest.fixture
def grant(tmp_path, monkeypatch):
    fake = FakeGrant(tmp_path)
    monkeypatch.setattr(ops_screenshot, "private_runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(ops_screenshot, "_environment", lambda: {"DISPLAY": ":1"})
    return fake


def test_screenshot_saves_the_x11_frame(grant, monkeypatch, tmp_path):
    monkeypatch.setattr(ops_screenshot, "capture_x11", lambda g: (bytes([0, 0, 255, 255]) * 6, 3, 2))
    result = ops_screenshot.screenshot(grant, {"max_width": None, "backend": "auto"})
    assert result["source"] == "x11" and (result["width"], result["height"]) == (3, 2)
    assert result["path"].startswith(str(tmp_path / ("a" * 16 + ".shots")))
    assert open(result["path"], "rb").read().startswith(b"\x89PNG")
    assert len(grant.callbacks) == 1
    ops_screenshot.screenshot(grant, {"max_width": None, "backend": "auto"})
    assert len(grant.callbacks) == 1  # one store per grant, removed when the grant closes
    grant.callbacks[0]()
    assert not (tmp_path / ("a" * 16 + ".shots")).exists()


def test_screenshot_falls_back_and_reports_every_failure(grant, monkeypatch):
    def broken(_grant):
        raise X11Error("no compositor")

    monkeypatch.setattr(ops_screenshot, "capture_x11", broken)
    monkeypatch.setattr(ops_screenshot, "capture_portal", lambda g: (encode_png(bytes(4), 1, 1)[0], (1, 1)))
    assert ops_screenshot.screenshot(grant, {"max_width": None, "backend": "auto"})["source"] == "portal"

    def denied(_grant):
        raise SessionError("Start cancelled or denied (1)")

    monkeypatch.setattr(ops_screenshot, "capture_portal", denied)
    with pytest.raises(SessionError, match="No screenshot backend worked.*x11: no compositor.*portal: Start cancelled"):
        ops_screenshot.screenshot(grant, {"max_width": None, "backend": "auto"})


def test_screenshot_without_a_display(grant, monkeypatch):
    monkeypatch.setattr(ops_screenshot, "_environment", lambda: {})
    with pytest.raises(SessionError, match="No screenshot backend"):
        ops_screenshot.screenshot(grant, {"max_width": None, "backend": "auto"})


def test_screenshot_rejects_tiny_widths(grant):
    with pytest.raises(SessionError, match="max-width"):
        ops_screenshot.screenshot(grant, {"max_width": 0, "backend": "auto"})


def test_window_identity_reads_the_approved_root(monkeypatch):
    root = SimpleNamespace(get_name=lambda: "Calculator", get_extents=lambda _coords: SimpleNamespace(x=1, y=2, width=3, height=4))
    gate = SimpleNamespace(_live_root=lambda: root, app="app")
    grant = SimpleNamespace(gate=gate, description={"pid": 7})
    monkeypatch.setattr(ops_screenshot, "_top_level_count", lambda app: 1)
    identity = ops_screenshot.window_identity(grant)
    assert identity == ops_screenshot.WindowIdentity(pid=7, title="Calculator", sole_window=True, extents=(1, 2, 3, 4))


def test_cli_parses_screenshot(monkeypatch):
    from desktop_control import window_cli

    sent = []
    monkeypatch.setattr(window_cli, "resolve_session", lambda explicit: "a" * 16)
    monkeypatch.setattr(window_cli, "request", lambda session, op, args=None: sent.append((op, args)) or {})
    window_cli.execute(window_cli.build_parser("linux-window").parse_args(["screenshot", "--max-width", "800"]))
    assert sent == [("screenshot", {"max_width": 800, "backend": "auto"})]


def test_x11_module_never_imports_gtk():
    assert "Gtk" not in vars(x11_capture) and "Gdk" not in vars(x11_capture)


# -- review fixes ----------------------------------------------------------------------------

def test_portal_is_not_asked_again_after_the_user_declines():
    calls = []

    def factory():
        calls.append(1)
        raise window_screenshot.PortalError("Start cancelled or denied (1)")

    portal = PortalCapture(factory)
    with pytest.raises(SessionError, match="cancelled"):
        portal.frame()
    with pytest.raises(SessionError, match="declined"):
        portal.frame()
    assert len(calls) == 1  # an agent cannot nag the person with repeated sharing dialogs


def test_portal_is_not_asked_again_after_the_prompt_times_out():
    calls = []

    def factory():
        calls.append(1)
        raise window_screenshot.PortalError("Start timed out")

    portal = PortalCapture(factory)
    for _ in range(2):
        with pytest.raises(SessionError):
            portal.frame()
    assert len(calls) == 1


def test_portal_other_failures_may_be_retried():
    calls = []

    def factory():
        calls.append(1)
        raise window_screenshot.PortalError("CreateSession failed (2)")

    portal = PortalCapture(factory)
    for _ in range(2):
        with pytest.raises(SessionError, match="failed"):
            portal.frame()
    assert len(calls) == 2


class FakeDisplay:
    def __init__(self, states=(), bypass=(), origin=(0, 0)):
        self.states, self.bypass, self._origin = list(states), list(bypass), origin

    def atom(self, name):
        return {"_NET_WM_STATE_FULLSCREEN": 99}.get(name, 1)

    def cardinals(self, window, name, kind="CARDINAL"):
        return {"_NET_WM_STATE": self.states, "_NET_WM_BYPASS_COMPOSITOR": self.bypass}.get(name, [])

    def origin(self, window):
        return self._origin


@pytest.mark.parametrize(("display", "message"), [
    (FakeDisplay(states=[5, 99]), "full screen"),
    (FakeDisplay(bypass=[1]), "bypass"),
])
def test_unredirected_windows_are_refused(display, message):
    # A compositor may stop redirecting a full-screen window, so its pixels would be read from the
    # screen and could include notifications or other windows on top.
    with pytest.raises(X11Error, match=message):
        x11_capture.require_redirected(display, 1)


def test_redirected_windows_pass():
    x11_capture.require_redirected(FakeDisplay(states=[5], bypass=[2]), 1)


@pytest.mark.parametrize(("origin", "box", "ok"), [
    ((0, 0), (0, 0, 1920, 1080), True),
    ((-10, 0), (0, 0, 500, 500), False),
    ((-10, 0), (20, 0, 400, 500), True),  # the off-screen part is only shadow, cropped away
    ((1600, 900), (0, 0, 500, 500), False),
])
def test_off_screen_windows_get_a_clear_error(origin, box, ok):
    display = FakeDisplay(origin=origin)
    if ok:
        x11_capture.require_on_screen(display, 1, box, (1920, 1080))
    else:
        with pytest.raises(X11Error, match="partly off screen"):
            x11_capture.require_on_screen(display, 1, box, (1920, 1080))


def test_registry_keeps_plugin_order_even_if_a_plugin_was_imported_first():
    names = list(window_ops.load())
    assert names.index("observe") < names.index("screenshot")
    reordered = window_ops._ordered({"screenshot": window_ops.get("screenshot"), "observe": window_ops.get("observe")})
    assert list(reordered) == ["observe", "screenshot"]
