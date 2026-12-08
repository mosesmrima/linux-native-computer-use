from types import SimpleNamespace

import pytest

from desktop_control import grant_store as gs
from desktop_control.remembered_select import Candidate, Choice, pick_window
from desktop_control.window_session import SessionError

NOW = 1_800_000_000.0
CALC = gs.AppIdentity(exe="/usr/bin/gnome-calculator", app_id="org.gnome.Calculator")
EDIT = gs.AppIdentity(exe="/usr/bin/gedit")


class Store:
    """In-memory stand-in for grant_store with the same lookup rules."""

    def __init__(self, *records):
        self.records = list(records)
        self.remembered = []

    def load(self):
        return tuple(self.records)

    def find(self, query):
        return tuple(record for record in self.records if record.answers_to(query))

    def remember_days(self):
        return 30

    def remember(self, identity, name):
        self.remembered.append((identity, name))
        return SimpleNamespace(app=identity.key)


def record(identity):
    return gs.GrantRecord(app=identity.key, exe=identity.exe, script=None, app_id=identity.app_id, name="App",
                          granted_at=NOW, expires_at=NOW + 1)


def run(pid, app, store, windows, choice=None, identities=None):
    identities = identities or {10: CALC, 11: CALC, 20: EDIT}
    shown = []

    def chooser(chooser_pid, timeout, remember_days):
        shown.append((chooser_pid, remember_days))
        if choice is None:
            raise AssertionError("the chooser must not open")
        return choice

    def identify(owner):
        if owner not in identities:
            raise SessionError("gone")
        return identities[owner]

    pick = pick_window(pid, app, timeout=5, store=store, identify=identify, chooser=chooser,
                       windows=lambda wanted: [w for w in windows if wanted is None or w.owner == wanted])
    return pick, shown


def test_remembered_app_with_one_window_skips_the_chooser():
    pick, shown = run(None, "gnome-calculator", Store(record(CALC)),
                      [Candidate(10, "calc-ref", "Calculator"), Candidate(20, "edit-ref", "Text Editor")])
    assert shown == []
    assert (pick.owner, pick.ref, pick.remembered_app) == (10, "calc-ref", "org.gnome.Calculator")


def test_select_pid_of_remembered_app_skips_the_chooser():
    pick, shown = run(10, None, Store(record(CALC)), [Candidate(10, "calc-ref", "Calculator")])
    assert shown == [] and pick.remembered_app == "org.gnome.Calculator"


def test_several_windows_fall_back_to_the_chooser():
    choice = Choice(owner=10, ref="calc-2", name="Calculator", remember=False)
    pick, shown = run(None, "gnome-calculator", Store(record(CALC)),
                      [Candidate(10, "calc-1", "Calculator"), Candidate(10, "calc-2", "Calculator")], choice)
    assert shown == [(10, 30)]  # restricted to the one process that has the windows
    assert pick.ref == "calc-2" and pick.remembered_app is None


def test_windows_in_several_processes_open_the_full_chooser():
    choice = Choice(owner=11, ref="calc-b", name="Calculator", remember=False)
    _, shown = run(None, "gnome-calculator", Store(record(CALC)),
                   [Candidate(10, "calc-a", "Calculator"), Candidate(11, "calc-b", "Calculator")], choice)
    assert shown == [(None, 30)]


def test_unknown_app_is_an_error():
    with pytest.raises(SessionError, match="not a remembered app"):
        run(None, "gedit", Store(record(CALC)), [Candidate(20, "edit-ref", "Text Editor")])


def test_remembered_app_without_windows_is_an_error():
    with pytest.raises(SessionError, match="No open window"):
        run(None, "gnome-calculator", Store(record(CALC)), [Candidate(20, "edit-ref", "Text Editor")])


def test_identity_not_name_decides():
    # A different program whose window claims to be the Calculator does not match the record.
    with pytest.raises(SessionError, match="No open window"):
        run(None, "gnome-calculator", Store(record(CALC)), [Candidate(20, "fake", "Calculator")])


def test_pid_of_unremembered_app_uses_the_chooser():
    choice = Choice(owner=20, ref="edit-ref", name="Text Editor", remember=False)
    pick, shown = run(20, None, Store(record(CALC)), [Candidate(20, "edit-ref", "Text Editor")], choice)
    assert shown == [(20, 30)] and pick.remembered_app is None and pick.stored_app is None


def test_ticking_remember_stores_the_chosen_app():
    store = Store()
    choice = Choice(owner=20, ref="edit-ref", name="Text Editor", remember=True)
    pick, shown = run(None, None, store, [Candidate(20, "edit-ref", "Text Editor")], choice)
    assert shown == [(None, 30)]
    assert store.remembered == [(EDIT, "Text Editor")]
    assert pick.stored_app == "gedit" and pick.remember_error is None


def test_remember_failure_keeps_the_grant():
    choice = Choice(owner=30, ref="py-ref", name="Script", remember=True)
    pick, _ = run(None, None, Store(), [Candidate(30, "py-ref", "Script")], choice)
    assert pick.ref == "py-ref" and pick.stored_app is None and pick.remember_error == "gone"


def test_plain_select_never_reads_records():
    class Exploding(Store):
        def load(self):
            raise AssertionError("not needed")

    choice = Choice(owner=20, ref="edit-ref", name="Text Editor", remember=False)
    pick, _ = run(None, None, Exploding(record(EDIT)), [Candidate(20, "edit-ref", "Text Editor")], choice)
    assert pick.remembered_app is None


class Broken(Store):
    def load(self):
        raise SessionError("grants.json is not valid JSON")

    def find(self, query):
        return self.load()

    def remember_days(self):
        return self.load()


def test_unreadable_store_does_not_block_plain_select():
    choice = Choice(owner=20, ref="edit-ref", name="Text Editor", remember=False)
    pick, shown = run(None, None, Broken(), [Candidate(20, "edit-ref", "Text Editor")], choice)
    assert shown == [(None, None)]  # the chooser opens without the remember switch
    assert pick.ref == "edit-ref"


def test_unreadable_store_with_pid_opens_the_chooser():
    choice = Choice(owner=20, ref="edit-ref", name="Text Editor", remember=False)
    pick, shown = run(20, None, Broken(), [Candidate(20, "edit-ref", "Text Editor")], choice)
    assert shown == [(20, None)] and pick.remembered_app is None


def test_unreadable_store_with_app_is_an_error():
    with pytest.raises(SessionError, match="not valid JSON"):
        run(None, "gedit", Broken(), [Candidate(20, "edit-ref", "Text Editor")])


def test_open_always_shows_the_chooser_even_for_a_remembered_app():
    # `open` told the operator they would pick the window, so remembered records must not skip it.
    choice = Choice(owner=10, ref="calc-ref", name="Calculator", remember=False)
    store = Store(record(CALC))
    windows = [Candidate(10, "calc-ref", "Calculator")]
    pick = pick_window(10, None, timeout=5, store=store, identify=lambda owner: CALC,
                       chooser=lambda pid, timeout, days: choice,
                       windows=lambda wanted: windows, use_remembered=False)
    assert pick.remembered_app is None and pick.ref == "calc-ref"
    with pytest.raises(SessionError):
        pick_window(None, "gnome-calculator", timeout=5, store=store, use_remembered=False,
                    chooser=lambda *a: choice, windows=lambda wanted: windows)
