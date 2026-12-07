"""Retain the desktop's restore token without exposing it to logs or arguments."""

import json
import fcntl
import os
import stat
import tempfile
from pathlib import Path
from contextlib import contextmanager
from uuid import UUID

from .portal import DesktopPortal, MONITOR, PortalError

KEYBOARD_AND_POINTER = 3


def grant_directory():
    state_root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    directory = state_root / "native-linux-desktop-control"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PortalError(f"Grant directory must be private and owned by this user: {directory}")
    return directory


def read_token(directory):
    try:
        fd = os.open(directory / "grant.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PortalError("Grant file must be private and owned by this user")
        with os.fdopen(os.dup(fd)) as source:
            value = json.loads(source.read(2048))["restore_token"]
        return str(UUID(value))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise PortalError("Saved grant is invalid") from error
    finally:
        os.close(fd)


def save_token(directory, token):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as output:
            temp = Path(output.name)
            json.dump({"restore_token": str(UUID(token))}, output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        temp.replace(directory / "grant.json")
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@contextmanager
def session_lock(directory):
    lock_fd = os.open(directory / "grant.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PortalError("Another local controller holds the desktop input lock") from error

        def release():
            nonlocal lock_fd
            if lock_fd is not None:
                os.close(lock_fd)
                lock_fd = None

        yield release
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


@contextmanager
def retained_session(directory, *, prompt_timeout, require_saved=False):
    with session_lock(directory) as release:
        restore_token = read_token(directory)
        if require_saved and not restore_token:
            raise PortalError("No saved desktop grant. Run the grant command first.")
        with DesktopPortal().start(
            devices=KEYBOARD_AND_POINTER, sources=MONITOR, persistent=True,
            restore_token=restore_token, prompt_timeout=prompt_timeout,
        ) as session:
            value = session.grant.get("restore_token")
            if value is None:
                raise PortalError("The desktop did not retain access. Enable Remember This Selection.")
            if session.grant.get("devices", 0) & KEYBOARD_AND_POINTER != KEYBOARD_AND_POINTER:
                raise PortalError("The desktop did not grant both keyboard and pointer access.")
            session.require_stream(source_type=MONITOR)
            save_token(directory, value)
            session.on_close(release)
            yield session, restore_token is not None
