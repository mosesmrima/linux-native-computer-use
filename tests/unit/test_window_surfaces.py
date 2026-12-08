from fake_atspi import Node, R, S

from desktop_control import window_surfaces as wsurf

SHOWN = (S.SENSITIVE, S.SHOWING)


def test_surface_kinds():
    assert wsurf.surface_kind(Node(R.DIALOG, "Save", states=SHOWN)) == "dialog"
    assert wsurf.surface_kind(Node(R.ALERT, "Error", states=SHOWN)) == "alert"
    assert wsurf.surface_kind(Node(R.FRAME, "Save changes?", states=(*SHOWN, S.MODAL))) == "dialog"
    menu = Node(R.WINDOW, states=SHOWN, children=[Node(R.MENU)])
    assert wsurf.surface_kind(menu) == "menu"
    assert wsurf.surface_kind(Node(R.WINDOW, states=SHOWN, children=[Node(R.LIST)])) == "popover"
    completion = Node(R.WINDOW, states=SHOWN, children=[Node(R.SCROLL_PANE)])
    assert wsurf.surface_kind(completion) == "popover"


def test_out_of_scope_top_levels():
    # Another ordinary main window of the same application is never a surface.
    assert wsurf.surface_kind(Node(R.FRAME, "Document 2", states=SHOWN)) is None
    assert wsurf.surface_kind(Node(R.DIALOG, "Hidden", states=(S.SENSITIVE,))) is None
    assert wsurf.surface_kind(Node(R.DIALOG, "Gone", states=(*SHOWN, S.DEFUNCT))) is None
    assert wsurf.surface_kind(Node(R.WINDOW, states=SHOWN, children=[Node(R.TOOL_TIP)])) is None
    # A bare top-level WINDOW is only a popup when it holds menu or list content; an ordinary
    # secondary window (a tool window, a palette) of the same application stays out of scope.
    other = Node(R.WINDOW, "Palette", states=SHOWN, children=[Node(R.PANEL, children=[Node(R.PUSH_BUTTON)])])
    assert wsurf.surface_kind(other) is None
    assert wsurf.surface_kind(Node(R.WINDOW, states=SHOWN)) is None


def test_app_surfaces_excludes_granted_window_and_caps_count():
    main = Node(R.FRAME, "Main", states=(*SHOWN, S.MODAL), path="/w/main")
    dialogs = [Node(R.DIALOG, f"D{i}", states=SHOWN, path=f"/w/d{i}") for i in range(6)]
    other = Node(R.FRAME, "Other main", states=SHOWN, path="/w/other")
    app = Node(R.APPLICATION, children=[main, other, *dialogs])
    found = wsurf.app_surfaces(app, "/w/main")
    assert [s.node.name for s in found] == ["D0", "D1", "D2", "D3"]
    assert all(s.kind == "dialog" for s in found)


def test_inline_popups():
    opener = Node(R.TOGGLE_BUTTON, "Options", states=(*SHOWN, S.HAS_POPUP, S.PRESSED))
    assert wsurf.inline_popup_kind(opener) == "popover"
    assert wsurf.inline_popup_kind(Node(R.POPUP_MENU, states=SHOWN)) == "menu"
    assert wsurf.inline_popup_kind(Node(R.TOGGLE_BUTTON, "Closed", states=(*SHOWN, S.HAS_POPUP))) is None


def test_matches_kind():
    assert wsurf.matches_kind("menu", "any")
    assert wsurf.matches_kind("alert", "dialog")
    assert not wsurf.matches_kind("menu", "dialog")
