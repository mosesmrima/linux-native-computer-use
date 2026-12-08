"""Remembered app permissions: the operator ticked "Remember this app" in the chooser.

A record binds an application by a stable identity the app cannot rename at will: the resolved
executable from ``/proc/PID/exe`` (plus the script path for interpreters such as python3). The
window title and the accessible application name are app-controlled and are never used to match.
Records live in ``$XDG_CONFIG_HOME/native-linux-computer-use/grants.json`` (directory 0700, file
0600, atomic replace, symlinks refused) and expire, by default after 30 days.

Only the chooser (a click by the person at the desktop) adds records; agents may list and revoke
them, which only narrows access. ``restore_token`` is reserved for a future xdg-desktop-portal
ScreenCast restore token (``persist_mode=2``) so a remembered visual grant could skip the portal
dialog too; nothing writes it yet and it is never shown to agents.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .window_session import SessionError

DEFAULT_REMEMBER_DAYS = 30
MAX_REMEMBER_DAYS = 365
STORE_LIMIT = 1 << 20
VERSION = 1
DESKTOP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
LOCK_SECONDS = 5.0
# Shared runtimes: many apps run the same executable, so the app file (script, module, bundle) is
# part of the identity. /usr/bin/gjs resolves to gjs-console; system Electron serves many apps.
INTERPRETER = re.compile(r"(python|pypy|perl|ruby|node|nodejs|gjs|gjs-console|java|sh|bash|dash|zsh|ksh|mksh|fish"
                         r"|tcsh|csh|lua|luajit|php|tclsh|wish|electron|mono|mono-sgen|dotnet)[0-9.]*")
# Interpreters whose -m takes a module *file* rather than a module name.
MODULE_FILE_INTERPRETERS = re.compile(r"gjs(-console)?")
_STR_FIELDS = ("app", "exe", "name")
_OPTIONAL_STR_FIELDS = ("script", "app_id", "restore_token")


@dataclass(frozen=True)
class AppIdentity:
    exe: str
    script: str | None = None
    app_id: str | None = None  # desktop file id from the launcher environment; a label only

    @property
    def key(self) -> str:
        return self.app_id or Path(self.script or self.exe).name


@dataclass(frozen=True)
class GrantRecord:
    app: str
    exe: str
    script: str | None
    app_id: str | None
    name: str  # accessible application name at grant time, for display only
    granted_at: float
    expires_at: float
    restore_token: str | None = None  # reserved: portal ScreenCast restore token (see module docstring)

    def matches(self, identity: AppIdentity) -> bool:
        return self.exe == identity.exe and self.script == identity.script

    def answers_to(self, query: str) -> bool:
        names = {self.app, self.app_id, self.exe, self.script, Path(self.exe).name}
        if self.script:
            names.add(Path(self.script).name)
        return query in names - {None}

    def public(self) -> dict[str, Any]:
        view = {key: value for key, value in asdict(self).items() if key != "restore_token"}
        view["granted_at"], view["expires_at"] = _iso(self.granted_at), _iso(self.expires_at)
        return view


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -- process identity ----------------------------------------------------------------------------

def identity_for_pid(pid: int, *, proc: Path = Path("/proc")) -> AppIdentity:
    base = proc / str(pid)
    try:
        exe = os.readlink(base / "exe")
        argv = (base / "cmdline").read_bytes().split(b"\0")
    except OSError as error:
        raise SessionError(f"Cannot identify process {pid}: {error.strerror or error}") from error
    if exe.endswith(" (deleted)"):
        raise SessionError("The application's executable was replaced since it started; restart it to remember it")
    script = None
    if INTERPRETER.fullmatch(Path(exe).name):
        arguments = [arg.decode(errors="surrogateescape") for arg in argv[1:] if arg]
        script = _script_argument(arguments, base, module_file=bool(MODULE_FILE_INTERPRETERS.fullmatch(Path(exe).name)))
        if script is None:
            raise SessionError(f"{Path(exe).name} is an interpreter and no script file identifies the app")
    return AppIdentity(exe=exe, script=script, app_id=_desktop_id(base))


def _script_argument(arguments: list[str], base: Path, *, module_file: bool = False) -> str | None:
    for argument in arguments:
        if argument == "-m" and module_file:
            continue  # gjs -m FILE: the next argument is the app's module file
        if argument in ("-c", "-m", "-e", "--eval"):
            return None  # inline code or a module name, not a file we can bind to
        if argument.startswith("-"):
            continue
        path = Path(argument)
        if not path.is_absolute():
            try:
                path = Path(os.readlink(base / "cwd")) / path  # relative to the app, not to us
            except OSError:
                return None
        return str(path.resolve()) if path.is_file() else None
    return None


def _desktop_id(base: Path) -> str | None:
    try:
        environ = (base / "environ").read_bytes().split(b"\0")
    except OSError:
        return None
    variables = dict(entry.split(b"=", 1) for entry in environ if b"=" in entry)
    # GIO sets both for the process it launched; children inherit them, so the PID must be this one.
    if variables.get(b"GIO_LAUNCHED_DESKTOP_FILE_PID") != base.name.encode():
        return None
    name = Path(variables.get(b"GIO_LAUNCHED_DESKTOP_FILE", b"").decode(errors="replace")).name
    stem = name.removesuffix(".desktop")
    return stem if name.endswith(".desktop") and DESKTOP_ID.fullmatch(stem) else None


# -- storage -------------------------------------------------------------------------------------

def store_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    configured = env.get("XDG_CONFIG_HOME") or ""
    # The XDG spec says relative values are invalid; they would resolve against the daemon's cwd.
    base = Path(configured) if os.path.isabs(configured) else Path(env.get("HOME") or Path.home()) / ".config"
    return base / "native-linux-computer-use" / "grants.json"


def _private_dir(path: Path, *, create: bool) -> bool:
    directory = path.parent
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise SessionError(f"Refusing to use {directory}: it must be a directory owned by this user, not a symlink")
    if info.st_mode & 0o077:
        directory.chmod(0o700)
    return True


def _read(path: Path) -> dict[str, Any]:
    if not _private_dir(path, create=False):
        return {"version": VERSION, "grants": []}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return {"version": VERSION, "grants": []}
    except OSError as error:
        raise SessionError(f"Refusing to read {path}: {error.strerror} (symlinks are not allowed)") from error
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise SessionError(f"Refusing to read {path}: it must be a file owned by this user, mode 0600")
        raw = handle.read(STORE_LIMIT + 1)
    if len(raw) > STORE_LIMIT:
        raise SessionError(f"{path} (grants.json) is too large")
    return _parse(raw, path)


def _parse(raw: bytes, path: Path) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise SessionError(f"{path} (grants.json) is not valid JSON; fix or delete it") from error
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("grants"), list):
        raise SessionError(f"{path} (grants.json) has an unknown format; fix or delete it")
    for entry in data["grants"]:
        _record(entry, path)
    return data


def _record(entry: Any, path: Path) -> GrantRecord:
    problem = f"{path} (grants.json) holds an invalid record; fix or delete it"
    if not isinstance(entry, dict):
        raise SessionError(problem)
    if any(not isinstance(entry.get(key), str) or not entry[key] for key in _STR_FIELDS):
        raise SessionError(problem)
    if any(entry.get(key) is not None and not isinstance(entry[key], str) for key in _OPTIONAL_STR_FIELDS):
        raise SessionError(problem)
    times = (entry.get("granted_at"), entry.get("expires_at"))
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in times):
        raise SessionError(problem)
    return GrantRecord(app=entry["app"], exe=entry["exe"], script=entry.get("script"), app_id=entry.get("app_id"),
                       name=entry["name"], granted_at=float(times[0]), expires_at=float(times[1]),
                       restore_token=entry.get("restore_token"))


def _write(path: Path, data: dict[str, Any]) -> None:
    if path.is_symlink():
        raise SessionError(f"Refusing to replace {path}: symlinks are not allowed")
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".grants-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    _private_dir(path, create=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _acquire(directory, path)
        yield
    finally:
        os.close(directory)


def _acquire(directory: int, path: Path) -> None:
    deadline = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise SessionError(f"{path.parent} is busy (another process holds its lock); try again") from None
            time.sleep(0.05)


def _remember_days_of(data: dict[str, Any]) -> int:
    settings = data.get("settings") or {}
    days = settings.get("remember_days", DEFAULT_REMEMBER_DAYS) if isinstance(settings, dict) else None
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_REMEMBER_DAYS:
        raise SessionError(f"grants.json settings.remember_days must be a whole number from 1 to {MAX_REMEMBER_DAYS}")
    return days


def _live(data: dict[str, Any], path: Path, now: float) -> tuple[GrantRecord, ...]:
    return tuple(record for record in (_record(entry, path) for entry in data["grants"]) if record.expires_at > now)


def _serialise(data: dict[str, Any], records: tuple[GrantRecord, ...]) -> dict[str, Any]:
    return {**data, "version": VERSION, "grants": [asdict(record) for record in records]}


# -- public API ----------------------------------------------------------------------------------

def remember_days(env: dict[str, str] | None = None) -> int:
    return _remember_days_of(_read(store_path(env)))


def load(*, env: dict[str, str] | None = None, now: float | None = None) -> tuple[GrantRecord, ...]:
    path = store_path(env)
    return _live(_read(path), path, time.time() if now is None else now)


def find(query: str, *, env: dict[str, str] | None = None, now: float | None = None) -> tuple[GrantRecord, ...]:
    return tuple(record for record in load(env=env, now=now) if record.answers_to(query))


def remember(identity: AppIdentity, name: str, *, env: dict[str, str] | None = None,
             now: float | None = None) -> GrantRecord:
    """Store (or renew) the operator's permission for an app. Only the chooser calls this."""
    now = time.time() if now is None else now
    path = store_path(env)
    with _locked(path):
        data = _read(path)
        days = _remember_days_of(data)
        record = GrantRecord(app=identity.key, exe=identity.exe, script=identity.script, app_id=identity.app_id,
                             name=name or identity.key, granted_at=now, expires_at=now + days * 86400)
        kept = tuple(other for other in _live(data, path, now) if not other.matches(identity))
        _write(path, _serialise(data, (*kept, record)))
    return record


def revoke(query: str, *, env: dict[str, str] | None = None, now: float | None = None) -> tuple[str, ...]:
    now = time.time() if now is None else now
    path = store_path(env)
    with _locked(path):
        data = _read(path)
        records = _live(data, path, now)
        removed = tuple(record.app for record in records if record.answers_to(query))
        if not removed:
            raise SessionError(f"No remembered app matches {query!r}. List them with: grants")
        _write(path, _serialise(data, tuple(record for record in records if not record.answers_to(query))))
    return removed
