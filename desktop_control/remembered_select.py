"""Choose the window for a new grant: a remembered app's only window, or the operator's pick.

``select`` (no flags) always opens the chooser. ``select --app APP`` and ``select --pid PID`` skip it
only when the operator earlier ticked "Remember this app" for that application (matched by
executable identity, see ``grant_store``) and exactly one of its windows is open. Otherwise the
chooser opens as usual; if the operator ticks the box there, the choice is remembered.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from . import grant_store
from .window_session import SessionError


@dataclass(frozen=True)
class Candidate:
    owner: int
    ref: Any
    name: str  # accessible application name, display only


@dataclass(frozen=True)
class Choice:
    owner: int
    ref: Any
    name: str
    remember: bool


@dataclass(frozen=True)
class Pick:
    owner: int
    ref: Any
    remembered_app: str | None = None  # the chooser was skipped for this remembered app
    stored_app: str | None = None  # the operator ticked "Remember this app" just now
    remember_error: str | None = None  # why ticking it could not be honoured


def _matching(records: Sequence[grant_store.GrantRecord], candidates: Sequence[Candidate],
              identify: Callable[[int], grant_store.AppIdentity]) -> list[tuple[Candidate, grant_store.GrantRecord]]:
    identities: dict[int, grant_store.AppIdentity | None] = {}
    found = []
    for candidate in candidates:
        if candidate.owner not in identities:
            try:
                identities[candidate.owner] = identify(candidate.owner)
            except SessionError:
                identities[candidate.owner] = None  # exited, or an interpreter without a script
        identity = identities[candidate.owner]
        record = next((r for r in records if identity is not None and r.matches(identity)), None)
        if record is not None:
            found.append((candidate, record))
    return found


def _records_for_pid(store: Any) -> tuple[grant_store.GrantRecord, ...]:
    try:
        return store.load()
    except SessionError:
        return ()  # an unreadable store must not block the chooser; select --app reports it


def _remember_days(store: Any) -> int | None:
    try:
        return store.remember_days()
    except SessionError:
        return None  # hide the switch: a choice could not be stored anyway


def pick_window(pid: int | None, app: str | None, *, timeout: float, store: Any = grant_store,
                windows: Callable[[int | None], Sequence[Candidate]] | None = None,
                chooser: Callable[[int | None, float, int], Choice] | None = None,
                identify: Callable[[int], grant_store.AppIdentity] = grant_store.identity_for_pid,
                use_remembered: bool = True) -> Pick:
    if windows is None or chooser is None:
        from .window_picker import choose_window_remember, list_windows
        windows, chooser = windows or list_windows, chooser or choose_window_remember
    if not use_remembered and app:
        raise SessionError("--app needs remembered apps; it cannot be combined with an explicit chooser")
    records = () if not use_remembered else store.find(app) if app else _records_for_pid(store) if pid is not None else ()
    if app and not records:
        raise SessionError(f"{app} is not a remembered app. Run select without --app; the operator can turn on "
                           "'Remember this app' in the chooser. List remembered apps with: grants")
    if records:
        matches = _matching(records, windows(pid), identify)
        if len(matches) == 1:
            candidate, record = matches[0]
            return Pick(candidate.owner, candidate.ref, remembered_app=record.app)
        if app and not matches:
            raise SessionError(f"No open window of remembered app {app}" + (f" in process {pid}" if pid else ""))
        owners = {candidate.owner for candidate, _ in matches}
        if pid is None and len(owners) == 1:
            pid = owners.pop()
    choice = chooser(pid, timeout, _remember_days(store))
    if not choice.remember:
        return Pick(choice.owner, choice.ref)
    try:
        stored = store.remember(identify(choice.owner), choice.name)
    except SessionError as error:
        return Pick(choice.owner, choice.ref, remember_error=str(error))
    return Pick(choice.owner, choice.ref, stored_app=stored.app)
