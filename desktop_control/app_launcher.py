"""List installed desktop apps and open one only after the operator allows it.

linux-window never runs a program the agent names. `open` accepts only the ID of an installed,
listable desktop entry, asks the person at the computer in a native dialog (default: Deny,
timeout: Deny), launches the entry exactly as the desktop would - no files, URIs or arguments -
and then runs the normal window chooser restricted to the new app's process.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from .window_session import SessionError

CONFIRM_SECONDS = 60
WINDOW_SECONDS = 30
ALLOW_DELAY_MS = 1000  # Allow stays insensitive briefly, so a keystroke already in flight cannot approve.
_APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,240}\.desktop")
# Only names from this fixed list appear in the dialog: an agent cannot put its own words there.
_AGENTS = (("CLAUDECODE", "Claude Code"), ("CODEX_SANDBOX", "Codex"), ("CODEX_THREAD_ID", "Codex"),
           ("CODEX_HOME", "Codex"), ("GEMINI_CLI", "Gemini CLI"), ("CURSOR_AGENT", "Cursor"),
           ("CURSOR_TRACE_ID", "Cursor"))
Window = tuple[int, str, str]  # (process ID, AT-SPI provider, object path)
NAME_LIMIT = 80


def plain_text(value: str | None, limit: int = NAME_LIMIT) -> str:
    """Drop control and format characters (newlines, bidi overrides) and cap the length."""
    text = "".join(ch for ch in value or "" if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))
    return text if len(text) <= limit else f"{text[:limit]}..."


@dataclass(frozen=True)
class App:
    id: str
    name: str
    command: str = ""  # The entry's Exec line, shown to the operator; empty for D-Bus activation.
    source: str = ""  # The .desktop file the entry was read from.

    @classmethod
    def from_info(cls, info: Any) -> App:
        app_id = info.get_id()
        return cls(app_id, plain_text(info.get_name()) or app_id,
                   plain_text(info.get_commandline(), 300), plain_text(info.get_filename(), 300))

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name}


# -- choosing an app ------------------------------------------------------------------------

def normalize_app_id(app_id: str) -> str:
    """Return a desktop-file ID, refusing anything that could name a path or a command."""
    candidate = app_id if app_id.endswith(".desktop") else f"{app_id}.desktop"
    if not _APP_ID.fullmatch(candidate) or ".." in candidate:
        raise SessionError("Pass an app ID from `linux-window apps` (for example org.gnome.Calculator.desktop); "
                           "paths, URIs and commands are refused")
    return candidate


def is_launchable(info: Any) -> bool:
    app_id = info.get_id()
    if not app_id or not _APP_ID.fullmatch(app_id) or ".." in app_id:
        return False
    if info.get_nodisplay() or info.get_is_hidden() or not info.should_show():
        return False
    if info.get_boolean("Terminal"):
        return False  # A terminal app would open a shell-capable window.
    # Terminal emulators declare Terminal=false, yet their window is a shell outside any sandbox.
    return "TerminalEmulator" not in (info.get_categories() or "").split(";")


def list_apps(infos: Iterable[Any] | None = None) -> list[dict[str, str]]:
    if infos is None:
        infos = (info for info in Gio.AppInfo.get_all() if isinstance(info, Gio.DesktopAppInfo))
    apps = {App.from_info(info) for info in infos if is_launchable(info)}
    listed = {(app.id, app.name) for app in apps}
    return [{"id": app_id, "name": name} for app_id, name in sorted(listed, key=lambda e: (e[1].casefold(), e[0]))]


def find_app(app_id: str, *, lookup: Callable[[str], Any] = Gio.DesktopAppInfo.new) -> Any:
    desktop_id = normalize_app_id(app_id)
    try:
        info = lookup(desktop_id)
    except (TypeError, GLib.Error) as error:
        raise SessionError(f"Cannot read the app {desktop_id}: {error}") from error
    if info is None or not is_launchable(info):
        raise SessionError(f"No launchable app with ID {desktop_id}. Run: linux-window apps")
    return info


# -- the operator's confirmation ------------------------------------------------------------

def agent_name(env: Mapping[str, str]) -> str:
    return next((name for variable, name in _AGENTS if env.get(variable)), "An AI agent")


def prompt_text(agent: str, app: App) -> str:
    return f"{agent} wants to open {app.name}. Allow?"


def detail_text(app: App) -> str:
    """What will really run: the name comes from a file anyone running as the user could have written."""
    command = app.command or "(started by D-Bus activation)"
    return (f"App ID: {app.id}\nRuns: {command}\nFrom: {app.source or 'unknown'}\n"
            "It starts with no files or arguments. You will then choose which of its windows the agent may use.")


def confirm_in_dialog(agent: str, app: App, timeout: float) -> bool:
    """Ask in a GTK window the agent cannot operate. Deny, Escape, closing and timeout all deny."""
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    if not Gtk.init_check():
        raise SessionError("A graphical session is required to ask before opening an app")
    window = Gtk.Window(title="Allow opening an app?", default_width=420, resizable=False)
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for side in ("top", "bottom", "start", "end"):
        getattr(outer, f"set_margin_{side}")(18)
    window.set_child(outer)
    heading = Gtk.Label(label=prompt_text(agent, app), wrap=True, xalign=0)  # Plain text, never markup.
    heading.add_css_class("title-4")
    outer.append(heading)
    detail = Gtk.Label(label=detail_text(app), wrap=True, xalign=0)  # Plain text, never markup.
    detail.add_css_class("dim-label")
    outer.append(detail)
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
    deny, allow = Gtk.Button(label="Deny"), Gtk.Button(label="Allow", sensitive=False)
    buttons.append(deny)
    buttons.append(allow)
    outer.append(buttons)
    return _run_dialog(window, deny, allow, timeout)


def _run_dialog(window: Any, deny: Any, allow: Any, timeout: float) -> bool:
    from gi.repository import Gtk

    answer: list[bool] = []
    loop = GLib.MainLoop()

    def finish(value: bool) -> bool:
        if not answer:
            answer.append(value)
        loop.quit()
        return GLib.SOURCE_REMOVE

    deny.connect("clicked", lambda _button: finish(False))
    allow.connect("clicked", lambda _button: finish(True))
    window.connect("close-request", lambda _window: finish(False) or True)
    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", lambda _c, keyval, _code, _state: keyval == 0xff1b and not finish(False))
    window.add_controller(keys)
    window.set_default_widget(deny)
    window.present()
    deny.grab_focus()
    timers = [GLib.timeout_add(ALLOW_DELAY_MS, lambda: allow.set_sensitive(True) or GLib.SOURCE_REMOVE),
              GLib.timeout_add_seconds(max(1, int(timeout)), lambda: finish(False))]
    try:
        loop.run()
    finally:
        context = GLib.MainContext.default()
        for timer in timers:
            if context.find_source_by_id(timer):
                GLib.source_remove(timer)
        window.destroy()
        while context.iteration(False):
            pass
    return answer == [True]


# -- launching and finding the first window -------------------------------------------------

def launch(info: Any, *, context: Any = None) -> int | None:
    """Start the desktop entry with no URIs. Stdio goes to /dev/null so the agent's shell is not held."""
    pids: list[int] = []
    null = os.open(os.devnull, os.O_RDWR)
    try:
        info.launch_uris_as_manager_with_fds(
            [], context, GLib.SpawnFlags.SEARCH_PATH, None, None,
            lambda _info, pid, _data: pids.append(pid), None, null, null, null)
    except GLib.Error as error:
        raise SessionError(f"{info.get_name()} could not be started: {error.message}") from error
    finally:
        os.close(null)
    return pids[0] if pids and pids[0] > 0 else None  # D-Bus activated apps report no process.


# Variables that make a launched program load or run other code. The agent may control its own
# environment, so `open` must not hand these to the app the operator allowed (see sanitized_environment).
_CODE_LOADING_PREFIXES = ("LD_", "GTK_", "GIO_", "GI_", "GST_PLUGIN", "QT_PLUGIN", "QT_QPA_PLATFORM_PLUGIN",
                          "PYTHON", "PERL", "RUBY", "NODE_", "LUA_", "ELECTRON_", "MOZ_", "_JAVA_", "JAVA_TOOL")
_CODE_LOADING_NAMES = frozenset({"BASH_ENV", "ENV", "PROMPT_COMMAND", "GCONV_PATH", "LOCPATH", "HOSTALIASES",
                                 "LINUX_WINDOW_SESSION", "DESKTOP_CONTROL_AGENT_DESKTOP"})


def safe_path(home: str) -> str:
    """System program directories plus Flatpak/Snap exports; never the agent's PATH."""
    return ":".join(("/usr/local/bin", "/usr/bin", "/bin", "/usr/local/games", "/usr/games",
                     f"{home}/.local/share/flatpak/exports/bin", "/var/lib/flatpak/exports/bin", "/snap/bin"))


def sanitized_environment(env: Mapping[str, str]) -> dict[str, str]:
    """The environment `open` resolves and launches apps with: a fixed PATH and no code-loading variables."""
    clean = {key: value for key, value in env.items()
             if key not in _CODE_LOADING_NAMES and not key.startswith(_CODE_LOADING_PREFIXES)}
    clean["PATH"] = safe_path(env.get("HOME") or os.path.expanduser("~"))
    return clean


# Host-internal settings this process and its window session still need (the installed linux-window
# points DESKTOP_CONTROL_AGENT_DESKTOP at the bundled binary). The launched app never gets them:
# launch_context() unsets them.
_HOST_NAMES = ("DESKTOP_CONTROL_AGENT_DESKTOP",)


def use_sanitized_environment() -> None:
    """Replace this short-lived process's environment before any lookup, launch or session start."""
    clean = sanitized_environment(os.environ)
    kept = {name: os.environ[name] for name in _HOST_NAMES if name in os.environ}
    os.environ.clear()
    os.environ.update({**clean, **kept})


def launch_context() -> Any:
    context = Gio.AppLaunchContext()
    for variable in ("LINUX_WINDOW_SESSION", "DESKTOP_CONTROL_AGENT_DESKTOP"):
        context.unsetenv(variable)
    return context


def launch_detached(info: Any) -> int | None:
    return launch(info, context=launch_context())


def snapshot_windows() -> frozenset[Window]:
    from .semantics import AccessibleRef, Atspi, top_level_windows

    Atspi.set_timeout(1_000, 2_000)
    desktop, found = Atspi.get_desktop(0), set()
    for index in range(desktop.get_child_count() if desktop else 0):
        try:
            app = desktop.get_child_at_index(index)
            if app is None:
                continue
            pid = app.get_process_id()
            refs = (AccessibleRef.from_node(root) for root in top_level_windows(app))
            found.update((pid, ref.provider, ref.path) for ref in refs)
        except (GLib.Error, ValueError):
            continue  # An application exited while we looked.
    return frozenset(found)


def executable_of(pid: int) -> str | None:
    try:
        return os.path.realpath(f"/proc/{pid}/exe")
    except OSError:
        return None


def parent_of(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
            return int(stat.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def alive(pid: int) -> bool:
    return os.path.exists(f"/proc/{pid}")


def _descends_from(pid: int, ancestor: int, parent_of: Callable[[int], int]) -> bool:
    for _ in range(32):
        if pid == ancestor:
            return True
        if pid <= 1:
            return False
        pid = parent_of(pid)
    return False


def wait_for_window(pid: int | None, executable: str | None, before: frozenset[Window], *, timeout: float,
                    snapshot: Callable[[], frozenset[Window]] = snapshot_windows,
                    executable_of: Callable[[int], str | None] = executable_of,
                    alive: Callable[[int], bool] = alive, parent_of: Callable[[int], int] = parent_of,
                    sleep: Callable[[float], None] = time.sleep,
                    clock: Callable[[], float] = time.monotonic) -> int:
    """Return the process that owns the launched app's first new window."""
    deadline = clock() + timeout
    while True:
        new = snapshot() - before
        owners = sorted({owner for owner, _, _ in new})
        if pid is not None:
            launched = [owner for owner in owners if _descends_from(owner, pid, parent_of)]
            if launched:
                return launched[0]
        if pid is None or not alive(pid):
            # A single-instance app may hand the request to its running copy, which opens the window.
            same = [owner for owner in owners if executable and executable_of(owner) == executable]
            if same:
                return same[0]
        if clock() >= deadline:
            raise SessionError(f"The app started but showed no accessible window within {timeout:g} seconds")
        sleep(0.2)


def resolve_executable(name: str) -> str | None:
    found = GLib.find_program_in_path(name) if name else None
    return os.path.realpath(found) if found else None


# -- the whole flow -------------------------------------------------------------------------

def open_app(app_id: str, *, timeout: float, idle_minutes: float, accessibility: str, verify: bool = True,
             env: Mapping[str, str] | None = None, lookup: Callable[[str], Any] = Gio.DesktopAppInfo.new,
             confirm: Callable[[str, App, float], bool] = confirm_in_dialog,
             launch: Callable[[Any], int | None] = launch_detached,
             wait: Callable[..., int] = wait_for_window, start: Callable[..., dict[str, Any]] | None = None,
             snapshot: Callable[[], frozenset[Window]] = snapshot_windows,
             resolve_executable: Callable[[str], str | None] = resolve_executable) -> dict[str, Any]:
    if env is None:
        use_sanitized_environment()  # also what "Runs:" in the dialog is resolved against
    info = find_app(app_id, lookup=lookup)
    app = App.from_info(info)
    if start is None:
        from .window_session import check_desktop_reachable, start
        check_desktop_reachable()
    if not confirm(agent_name(os.environ if env is None else env), app, CONFIRM_SECONDS):
        raise SessionError(f"The operator declined opening {app.name}; nothing was started")
    before = snapshot()
    pid = launch(info)
    owner = wait(pid, resolve_executable(info.get_executable() or ""), before, timeout=WINDOW_SECONDS)
    # Always the chooser: the dialog promised the operator they pick the window, even for a remembered app.
    result = start(owner, accessibility=accessibility, idle_minutes=idle_minutes, timeout=timeout, verify=verify,
                   always_choose=True)
    return {**result, "opened": {**app.as_dict(), "pid": owner}}
