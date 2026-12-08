"""Read-only diagnostics: explain what works on this desktop and how to fix what does not.

Nothing here changes the system. Every check is independent so one failure never hides another.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop_control.compositor_assets import Host

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
SYMBOLS = {OK: "✓", WARN: "!", FAIL: "✗", INFO: "·"}
GNOME_SHELL = "48.7-0+deb13u2"
LIBMUTTER = "48.7-0+deb13u1"
KWIN = "6.3.6"
BUNDLED_CODEX = Path("/usr/lib/chatgpt/resources/codex")
APT_HINT = ("sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0 "
            "at-spi2-core")


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    hint: str = ""


def _run(command: list[str], timeout: float = 5) -> tuple[int, str]:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, str(error)
    return done.returncode, (done.stdout or done.stderr).strip()


def os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip().strip('"')
    return values


def check_platform(release: dict[str, str] | None = None, machine: str | None = None) -> Check:
    release = os_release() if release is None else release
    machine = machine or platform.machine()
    name = release.get("PRETTY_NAME", "unknown Linux")
    supported = release.get("ID") == "debian" and release.get("VERSION_ID") == "13" and machine == "x86_64"
    if supported:
        return Check("platform", OK, f"{name} on {machine}")
    return Check("platform", WARN, f"{name} on {machine}",
                 "Qualified compositor packages target Debian 13 amd64 (see: linux-native-computer-use "
                 "compositor list). Agent commands work on other GNOME/KDE desktops with AT-SPI, "
                 "on x86_64 and aarch64.")


AGENT_DESKTOP_DELIVERY = {"x86_64": "bundled agent-desktop", "aarch64": "agent-desktop downloaded at setup, pinned by SHA-256"}
ARCH_ALIASES = {"amd64": "x86_64", "arm64": "aarch64"}


def check_arch(machine: str | None = None) -> Check:
    raw = machine or platform.machine()
    arch = ARCH_ALIASES.get(raw, raw)
    if arch in AGENT_DESKTOP_DELIVERY:
        return Check("arch", OK, f"{arch}: agent commands supported ({AGENT_DESKTOP_DELIVERY[arch]})")
    return Check("arch", FAIL, f"{raw}: no pinned agent-desktop build",
                 "Agent commands support x86_64 and aarch64 Linux.")


def check_compositor_build(manifest: Path | None = None, host: Host | None = None) -> Check:
    from desktop_control import compositor_assets as ca

    where = host or ca.detect_host()
    try:
        path = manifest or ca.find_manifest(Path(__file__).parent)
        builds = ca.select_builds(ca.load_manifest(path), where)
    except ca.CompositorAssetError as error:
        return Check("compositor-pkg", WARN, f"compositor manifest unavailable: {error}",
                     "Reinstall the npm package; agent commands are unaffected.")
    if not builds:
        return Check("compositor-pkg", INFO,
                     f"no patched compositor build for {where.distro} {where.release} {where.arch}",
                     "Optional: agent commands work without compositor mode.")
    names = ", ".join(f"{b.id} ({b.status})" for b in builds)
    return Check("compositor-pkg", OK, names, "See: linux-native-computer-use compositor list")


def check_session(env: dict[str, str] | None = None) -> Check:
    env = dict(os.environ) if env is None else env
    kind = env.get("XDG_SESSION_TYPE", "unknown")
    desktop = env.get("XDG_CURRENT_DESKTOP", "unknown")
    if not (env.get("WAYLAND_DISPLAY") or env.get("DISPLAY")):
        return Check("session", FAIL, f"no graphical display ({kind})",
                     "Run from a terminal inside your desktop session.")
    if kind == "wayland":
        return Check("session", OK, f"Wayland, {desktop}")
    return Check("session", WARN, f"{kind}, {desktop}",
                 "Agent commands and accessibility turns work here. Compositor and visual modes need a "
                 "Wayland login.")


def check_python(executable: str = "/usr/bin/python3") -> Check:
    code, output = _run([executable, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"])
    if code:
        return Check("python", FAIL, f"{executable} not usable", "Install Debian's python3 package.")
    major, minor = (int(part) for part in output.split("."))
    if (major, minor) < (3, 11):
        return Check("python", FAIL, f"Python {output}", "System Python 3.11 or newer is required.")
    return Check("python", OK, f"{executable} {output}")


def check_introspection(executable: str = "/usr/bin/python3") -> list[Check]:
    checks = []
    for module, version, required in (("Gtk", "4.0", True), ("Atspi", "2.0", True),
                                      ("GdkPixbuf", "2.0", False), ("Gst", "1.0", False)):
        script = (f"import gi; gi.require_version({module!r}, {version!r}); "
                  f"from gi.repository import {module}")
        code, _ = _run([executable, "-I", "-c", script])
        if code == 0:
            checks.append(Check(f"gi:{module}", OK, f"{module} {version}"))
        else:
            checks.append(Check(f"gi:{module}", FAIL if required else WARN, f"{module} {version} missing",
                                APT_HINT if required else "Only needed for capture and visual modes."))
    return checks


def check_accessibility(executable: str = "/usr/bin/python3") -> Check:
    script = ("import gi; gi.require_version('Atspi', '2.0'); from gi.repository import Atspi; "
              "d = Atspi.get_desktop(0); print(d.get_child_count() if d else -1)")
    code, output = _run([executable, "-I", "-c", script], timeout=8)
    if code or not output.lstrip("-").isdigit() or int(output) < 0:
        return Check("accessibility", FAIL, "AT-SPI registry unreachable",
                     "Enable accessibility: gsettings set org.gnome.desktop.interface toolkit-accessibility true")
    apps = int(output)
    return Check("accessibility", OK if apps else WARN, f"{apps} accessible application(s)",
                 "" if apps else "Open the application you want to share first.")


def check_portal() -> Check:
    code, output = _run(["gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
                         "--object-path", "/org/freedesktop/portal/desktop", "--method",
                         "org.freedesktop.DBus.Properties.Get", "org.freedesktop.portal.RemoteDesktop",
                         "version"])
    if code:
        return Check("portal", WARN, "RemoteDesktop portal unavailable",
                     "Only needed for monitor sharing. Install xdg-desktop-portal-gnome or -kde.")
    version = output.strip("()<>, ").split()[-1] if output.strip() else "?"
    return Check("portal", OK, f"RemoteDesktop portal v{version}")


def check_tray(run: Callable[..., tuple[int, str]] = _run) -> Check:
    code, output = run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
                        "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.NameHasOwner",
                        "org.kde.StatusNotifierWatcher"])
    if code == 0 and "true" in output:
        return Check("tray", OK, "StatusNotifierWatcher present: the agent-active tray indicator shows")
    return Check("tray", INFO, "no StatusNotifierWatcher: no tray indicator",
                 "The Stop notification is still shown. For a tray indicator on GNOME, enable the "
                 "AppIndicator extension (gnome-shell-extension-appindicator); KDE Plasma has one built in.")


def find_codex(env: dict[str, str] | None = None) -> str | None:
    env = dict(os.environ) if env is None else env
    if BUNDLED_CODEX.is_file():
        return str(BUNDLED_CODEX)
    return shutil.which("codex", path=env.get("PATH"))


def check_codex(env: dict[str, str] | None = None) -> list[Check]:
    env = dict(os.environ) if env is None else env
    binary = find_codex(env)
    if binary is None:
        return [Check("codex", WARN, "Codex not found",
                      "Needed for codex-window --prompt turns. linux-window works with any agent.")]
    code, output = _run([binary, "--version"])
    checks = [Check("codex", OK if code == 0 else WARN, f"{binary} {output.splitlines()[0] if output else ''}")]
    home = Path(env.get("CODEX_HOME") or Path(env.get("HOME", str(Path.home()))) / ".codex")
    if (home / "auth.json").is_file() or (home / "config.toml").is_file():
        checks.append(Check("codex-login", OK, f"configuration in {home}"))
    else:
        checks.append(Check("codex-login", WARN, f"no configuration in {home}", f"Run: {binary} login"))
    return checks


def check_host(prefix: Path | None = None, env: dict[str, str] | None = None) -> list[Check]:
    env = dict(os.environ) if env is None else env
    prefix = prefix or Path(env.get("HOME", str(Path.home()))) / ".local"
    entry = prefix / "bin" / "codex-window"
    if not entry.exists():
        return [Check("host", FAIL, f"{entry} not installed", "Run: linux-native-computer-use setup")]
    release = entry.resolve().parent
    checks = [Check("host", OK, f"{entry} -> {release.name}")]
    bin_dir = str(entry.parent)
    if bin_dir not in env.get("PATH", "").split(os.pathsep):
        checks.append(Check("path", WARN, f"{bin_dir} is not on PATH",
                            f'Add to your shell profile: export PATH="{bin_dir}:$PATH"'))
    adapter = release / "agent-desktop"
    if adapter.is_file():
        code, output = _run([str(adapter), "--version"])
        expected = output == "agent-desktop 1.4.0"
        checks.append(Check("adapter", OK if expected else FAIL, output or "agent-desktop not runnable",
                            "" if expected else "Reinstall with: linux-native-computer-use setup"))
    return checks


def dpkg_version(package: str) -> str | None:
    code, output = _run(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", package])
    if code or not output.startswith("installed "):
        return None
    return output.split(" ", 1)[1]


def check_compositor(version_of: Callable[[str], str | None] = dpkg_version) -> list[Check]:
    checks = []
    shell, mutter = version_of("gnome-shell"), version_of("libmutter-16-0")
    if shell or mutter:
        matched = shell == GNOME_SHELL and mutter == LIBMUTTER
        checks.append(Check("gnome", OK if matched else WARN, f"gnome-shell {shell}, libmutter {mutter}",
                            "" if matched else f"Compositor mode needs gnome-shell {GNOME_SHELL} and "
                            f"libmutter-16-0 {LIBMUTTER}."))
    kwin = version_of("kwin-wayland") or version_of("kwin-common")
    if kwin:
        matched = kwin.startswith(KWIN)
        checks.append(Check("kde", OK if matched else WARN, f"kwin {kwin}",
                            "" if matched else f"Compositor mode needs KWin {KWIN}."))
    for desktop in ("gnome", "kde"):
        installed = version_of(f"native-window-control-{desktop}")
        if installed:
            checks.append(Check(f"package:{desktop}", OK, f"native-window-control-{desktop} {installed}",
                                f"Activate with: codex-window-session-{desktop} enable"))
    if not any(check.name.startswith("package:") for check in checks):
        checks.append(Check("compositor", INFO, "patched compositor not installed",
                            "Optional: only needed for --compositor mode. Run: linux-native-computer-use compositor install"))
    return checks


def run_checks(prefix: Path | None = None) -> list[Check]:
    checks: list[Check] = [check_platform(), check_arch(), check_session(), check_python()]
    host = partial(check_host, prefix) if prefix else check_host
    groups: Iterable[Callable[[], Check | list[Check]]] = (
        check_introspection, check_accessibility, check_portal, check_tray, check_codex, host,
        check_compositor, check_compositor_build)
    for group in groups:
        try:
            result = group()
        except Exception as error:  # noqa: BLE001 - a broken check must not hide the others
            label = getattr(group, "__name__", "host").removeprefix("check_")
            result = Check(label, FAIL, f"check crashed: {error}")
        checks.extend(result if isinstance(result, list) else [result])
    return checks


def render(checks: list[Check], *, color: bool = False) -> str:
    colors = {OK: "32", WARN: "33", FAIL: "31", INFO: "2"}
    lines = []
    for check in checks:
        symbol = SYMBOLS[check.status]
        if color:
            symbol = f"\033[{colors[check.status]}m{symbol}\033[0m"
        lines.append(f"{symbol} {check.name:<14} {check.detail}")
        if check.hint and check.status != OK:
            lines.append(f"  {'':<14} → {check.hint}")
    failures = sum(check.status == FAIL for check in checks)
    warnings = sum(check.status == WARN for check in checks)
    lines.append("")
    lines.append("Ready." if not failures else f"{failures} problem(s) need fixing.")
    if warnings:
        lines[-1] += f" {warnings} warning(s) limit optional modes."
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="doctor", description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print machine-readable results")
    parser.add_argument("--prefix", type=Path, help="Install prefix used with setup (default: ~/.local)")
    args = parser.parse_args(argv)
    checks = run_checks(args.prefix)
    if args.json:
        print(json.dumps([asdict(check) for check in checks], indent=2))
    else:
        print(render(checks, color=sys.stdout.isatty() and "NO_COLOR" not in os.environ))
    return 1 if any(check.status == FAIL for check in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
