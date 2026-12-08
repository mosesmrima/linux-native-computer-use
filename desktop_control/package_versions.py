"""Exact installed versions of distribution packages, as the compositor manifest pins them.

Debian/Ubuntu versions are dpkg's ``${Version}`` (``[epoch:]upstream-revision``), queried for the
host architecture first so a Multi-Arch: same library with a second architecture installed still
answers unambiguously. Fedora versions are ``[EPOCH:]VERSION-RELEASE``, the epoch only when set.
Anything ambiguous or unreadable is reported as not installed, so a requirement never matches by
accident.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from desktop_control.compositor_assets import Host

Runner = Callable[..., Any]
RPM_FORMAT = "%|EPOCH?{%{EPOCH}:}:{}|%{VERSION}-%{RELEASE}\\n"


def _output(run: Runner, command: list[str]) -> str | None:
    try:
        return run(command, text=True, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


def _dpkg_query(package: str, run: Runner) -> str | None:
    output = _output(run, ["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}\\n", package])
    if output is None:
        return None
    lines = output.splitlines()
    if len(lines) != 1 or not lines[0].startswith("installed "):
        return None
    return lines[0].split(" ", 1)[1]


def dpkg_version(package: str, arch: str, run: Runner = subprocess.check_output) -> str | None:
    """The installed version for this architecture, else for an Architecture: all package."""
    return _dpkg_query(f"{package}:{arch}", run) or _dpkg_query(package, run)


def rpm_version(package: str, run: Runner = subprocess.check_output) -> str | None:
    output = _output(run, ["rpm", "-q", "--qf", RPM_FORMAT, package])
    if output is None:
        return None
    lines = output.splitlines()
    return lines[0] if len(lines) == 1 and lines[0] else None


def version_query(host: Host, run: Runner = subprocess.check_output) -> Callable[[str], str | None]:
    """The installed-version lookup for this host's package manager."""
    if host.distro == "fedora":
        return lambda package: rpm_version(package, run)
    return lambda package: dpkg_version(package, host.arch, run)
