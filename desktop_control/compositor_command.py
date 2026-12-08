"""`linux-native-computer-use compositor list|download|install`: verified compositor packages.

Nothing here escalates privileges silently: as a normal user, install prints the package-manager
command that needs sudo instead of running it.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from desktop_control import compositor_assets as ca
from desktop_control.package_versions import version_query

Run = Callable[[list[str]], None]


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True)


@dataclass(frozen=True)
class Context:
    """Everything that touches the machine, replaceable in tests."""

    manifest: ca.Manifest
    host: ca.Host
    version_of: ca.VersionOf
    cache: Callable[[], Path] = ca.cache_dir
    opener: ca.Opener = ca.default_opener
    run: Run = _run
    euid: Callable[[], int] = os.geteuid
    say: Callable[[str], None] = print


def load_context(manifest_path: Path) -> Context:
    host = ca.detect_host()
    return Context(ca.load_manifest(manifest_path), host, version_query(host))


def list_builds(ctx: Context) -> int:
    ctx.say(f"This machine: {ctx.host.distro or 'unknown'} {ctx.host.release or '?'} {ctx.host.arch}")
    for line in ca.describe(ctx.manifest, ctx.host, ctx.version_of):
        ctx.say(line)
    ctx.say(f"Assets: https://github.com/{ctx.manifest.repository}/releases (tags compositor-vN)")
    return 0


def fetch(ctx: Context, desktop: str | None, sources: bool = False) -> ca.FetchedBuild:
    build = ca.choose_build(ctx.manifest, ctx.host, desktop, ctx.version_of)
    if build.status != "qualified":
        ctx.say(f"Note: {build.id} is {build.status}; it has not been verified on a real login.")
    return ca.fetch_build(build, ctx.manifest.repository, ctx.cache(), include_sources=sources, opener=ctx.opener)


def download(ctx: Context, desktop: str | None, sources: bool) -> int:
    fetched = fetch(ctx, desktop, sources)
    ctx.say(f"Verified {fetched.build.id}:")
    for path in (fetched.package, *fetched.sources):
        ctx.say(f"  {path}")
    return 0


def require_matching_compositor(ctx: Context, build: ca.Build) -> None:
    unmet = ca.unmet_requirements(build, ctx.version_of)
    if unmet:
        details = "; ".join(f"{name} {want} (installed: {have or 'none'})" for name, want, have in unmet)
        raise ca.CompositorAssetError(f"{build.id} needs exactly: {details}")


def package_command(build: ca.Build, package: Path) -> list[str]:
    if build.format == "deb":
        return ["apt-get", "install", str(package)]
    return ["dnf", "install", str(package)]


def install(ctx: Context, desktop: str | None) -> int:
    build = ca.choose_build(ctx.manifest, ctx.host, desktop, ctx.version_of)
    require_matching_compositor(ctx, build)
    fetched = fetch(ctx, build.desktop)
    command = package_command(build, fetched.package)
    if ctx.euid() == 0:
        ctx.say("Running: " + shlex.join(command))
        ctx.run(command)
    else:
        ctx.say(f"Verified {fetched.package}\nInstalling needs root. Run:\n  sudo {shlex.join(command)}")
    helper = f"codex-window-session-{build.desktop}"
    ctx.say(f"Then, as your normal user: {helper} enable && {helper} status\n"
            "Enablement takes effect in a new Wayland login. Undo with "
            f"`{helper} rollback` before removing the package.")
    return 0


def gnome_preview_package(ctx: Context) -> Path:
    """The verified GNOME package for the nested preview (requires the exact GNOME revisions)."""
    build = ca.choose_build(ctx.manifest, ctx.host, "gnome", ctx.version_of)
    require_matching_compositor(ctx, build)
    if build.format != "deb":
        raise ca.CompositorAssetError("The nested preview supports Debian packages only")
    return fetch(ctx, "gnome").package


def main(action: str, desktop: str | None, manifest_path: Path, sources: bool = False,
         ctx: Context | None = None) -> int:
    ctx = ctx or load_context(manifest_path)
    if action == "list":
        return list_builds(ctx)
    if action == "download":
        return download(ctx, desktop, sources)
    return install(ctx, desktop)
