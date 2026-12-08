"""Read the compositor build manifest and match a build to the installed distribution packages.

Stdlib only: the session helper inside each compositor package imports a copy of this file.
A build matches only when every package it requires is installed at exactly the listed version,
because the private compositor library replaces the distribution's copy at runtime.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

SCHEMA = 1
ENV_MANIFEST = "NATIVE_WINDOW_CONTROL_MANIFEST"
DESKTOPS = ("gnome", "kde")
DISTROS = ("debian", "ubuntu", "fedora")
ARCHES = ("amd64", "arm64")
FORMATS = ("deb", "rpm")
STATUSES = ("qualified", "experimental")
PENDING_TAG = "compositor-vPENDING"
_TAG = re.compile(r"compositor-v[1-9][0-9]*")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# GitHub renames release assets with other characters (e.g. "~" becomes "."), so every asset name
# in the manifest must already be the exact name GitHub serves.
_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")

VersionOf = Callable[[str], "str | None"]


class ManifestError(ValueError):
    """The manifest is missing, malformed or describes an unsupported build."""


@dataclass(frozen=True)
class Source:
    asset: str
    sha256: str


@dataclass(frozen=True)
class Build:
    id: str
    desktop: str
    distro: str
    release: str
    arch: str
    format: str
    tag: str
    asset: str
    sha256: str
    requires: tuple[tuple[str, str], ...]
    sources: tuple[Source, ...]
    status: str


@dataclass(frozen=True)
class Host:
    distro: str
    release: str
    arch: str


@dataclass(frozen=True)
class Match:
    """`build` is the exact match; `candidates` are the builds for this host and desktop."""

    build: "Build | Identity | None"
    candidates: "tuple[Build | Identity, ...]"


def release_asset_name(name: str) -> str:
    """The name GitHub serves for an uploaded file: Debian's "~" becomes "."."""
    return name.replace("~", ".")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ManifestError(message)


def _text(item: Mapping[str, object], key: str) -> str:
    value = item.get(key)
    _require(isinstance(value, str) and bool(value), f"build field {key!r} must be a non-empty string")
    return value  # type: ignore[return-value]


def _file(item: Mapping[str, object], key: str) -> str:
    value = _text(item, key)
    _require(bool(_FILE.fullmatch(value)), f"{key} {value!r} is not a plain file name")
    return value


def _digest(item: Mapping[str, object]) -> str:
    value = _text(item, "sha256")
    _require(bool(_SHA256.fullmatch(value)), f"sha256 {value!r} is not lowercase hex")
    return value


def _choice(item: Mapping[str, object], key: str, choices: Iterable[str]) -> str:
    value = _text(item, key)
    _require(value in choices, f"{key} {value!r} is not one of {', '.join(choices)}")
    return value


def _requires(item: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    value = item.get("requires")
    _require(isinstance(value, dict) and bool(value), "requires must list at least one package")
    pairs = tuple(value.items())  # type: ignore[union-attr]
    _require(all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in pairs),
             "requires maps package names to exact versions")
    return pairs


def _sources(item: Mapping[str, object]) -> tuple[Source, ...]:
    value = item.get("sources")
    _require(isinstance(value, list) and bool(value), "sources must list the corresponding source files")
    _require(all(isinstance(source, dict) for source in value), "each source is an object")  # type: ignore[union-attr]
    return tuple(Source(_file(source, "asset"), _digest(source)) for source in value)  # type: ignore[union-attr]


def parse_build(item: object, *, pending: bool = False) -> Build:
    _require(isinstance(item, dict), "each build is an object")
    tag = _text(item, "tag")  # type: ignore[arg-type]
    _require(bool(_TAG.fullmatch(tag)) or (pending and tag == PENDING_TAG), f"tag {tag!r} is not compositor-vN")
    build = Build(
        id=_text(item, "id"), desktop=_choice(item, "desktop", DESKTOPS),  # type: ignore[arg-type]
        distro=_choice(item, "distro", DISTROS), release=_text(item, "release"),  # type: ignore[arg-type]
        arch=_choice(item, "arch", ARCHES), format=_choice(item, "format", FORMATS),  # type: ignore[arg-type]
        tag=tag, asset=_file(item, "asset"), sha256=_digest(item),  # type: ignore[arg-type]
        requires=_requires(item), sources=_sources(item),  # type: ignore[arg-type]
        status=_choice(item, "status", STATUSES))  # type: ignore[arg-type]
    expected = f"{build.distro}-{build.release}-{build.desktop}-{build.arch}"
    _require(build.id == expected, f"build id {build.id!r} should be {expected!r}")
    return build


def parse_builds(items: object, *, pending: bool = False) -> tuple[Build, ...]:
    _require(isinstance(items, list), "builds must be a list")
    builds = tuple(parse_build(item, pending=pending) for item in items)  # type: ignore[union-attr]
    ids = [build.id for build in builds]
    _require(len(ids) == len(set(ids)), "build ids must be unique")
    _check_release_assets(builds)
    return builds


def _check_release_assets(builds: tuple[Build, ...]) -> None:
    """Within one release tag a file name means one file: packages are unique, shared sources agree."""
    packages = [(build.tag, build.asset) for build in builds]
    _require(len(packages) == len(set(packages)), "two builds publish the same package asset under one tag")
    digests: dict[tuple[str, str], str] = {}
    for build in builds:
        for source in build.sources:
            key = (build.tag, source.asset)
            _require(key not in set(packages), f"source {source.asset!r} reuses a package asset name")
            _require(digests.setdefault(key, source.sha256) == source.sha256,
                     f"source {source.asset!r} has two different sha256 values under {build.tag}")


def parse_manifest(data: object) -> tuple[Build, ...]:
    _require(isinstance(data, dict) and data.get("schema") == SCHEMA, f"manifest schema must be {SCHEMA}")
    _require("builds" in data, "manifest has no builds")  # type: ignore[operator]
    return parse_builds(data["builds"])  # type: ignore[index]


def load_manifest(path: Path) -> tuple[Build, ...]:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"cannot read compositor manifest {path}: {error}") from error
    return parse_manifest(data)


def find_manifest(env: Mapping[str, str], candidates: Iterable[Path]) -> Path | None:
    if env.get(ENV_MANIFEST):
        return Path(env[ENV_MANIFEST])
    return next((path for path in candidates if path.is_file()), None)


def default_candidates() -> tuple[Path, ...]:
    """The manifest next to this module in a checkout, the kit project, or the npm package root."""
    here = Path(__file__).resolve().parent
    relative = Path("integrations/release/compositor-manifest.json")
    return tuple(base / relative for base in (here.parent, *here.parents[1:3]))


def available_builds(env: Mapping[str, str] | None = None,
                     candidates: Iterable[Path] | None = None) -> tuple[Build, ...]:
    env = os.environ if env is None else env
    path = find_manifest(env, default_candidates() if candidates is None else candidates)
    return BUILTIN if path is None else load_manifest(path)


@dataclass(frozen=True)
class Identity:
    """The build.json a compositor package carries: which build it is and what it needs."""

    id: str
    desktop: str
    distro: str
    release: str
    arch: str
    requires: tuple[tuple[str, str], ...]
    status: str = "experimental"


def load_identity(path: Path) -> Identity:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"cannot read package identity {path}: {error}") from error
    _require(isinstance(data, dict) and data.get("schema") == SCHEMA, f"{path}: schema must be {SCHEMA}")
    return Identity(id=_text(data, "id"), desktop=_choice(data, "desktop", DESKTOPS),
                    distro=_choice(data, "distro", DISTROS), release=_text(data, "release"),
                    arch=_choice(data, "arch", ARCHES), requires=_requires(data))


def os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return {}
    pairs = (line.partition("=") for line in lines)
    return {key.strip(): value.strip().strip('"') for key, sep, value in pairs if sep}


def host_identity(release: Mapping[str, str], dpkg_arch: str) -> Host:
    return Host(release.get("ID", "unknown"), release.get("VERSION_ID", "unknown"), dpkg_arch)


def dpkg_architecture() -> str:
    try:
        return subprocess.check_output(["dpkg", "--print-architecture"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def dpkg_query(package: str) -> str | None:
    try:
        done = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", package],
                              capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode or not done.stdout.startswith("installed "):
        return None
    return done.stdout.split(" ", 1)[1]


def installed_version(package: str, arch: str, query: VersionOf = dpkg_query) -> str | None:
    """Architecture-qualified first, so a multiarch system reports the native library."""
    return query(f"{package}:{arch}") or query(package)


def evaluate(builds: Iterable[Build | Identity], host: Host, desktop: str, version_of: VersionOf) -> Match:
    candidates = tuple(build for build in builds if build.desktop == desktop and
                       (build.distro, build.release, build.arch) == (host.distro, host.release, host.arch))
    exact = next((build for build in candidates
                  if all(version_of(name) == version for name, version in build.requires)), None)
    return Match(exact, candidates)


def describe_requirements(build: "Build | Identity") -> str:
    return ", ".join(f"{name} {version}" for name, version in build.requires)


def _qualified(desktop: str, asset: str, sha256: str, requires: tuple[tuple[str, str], ...],
               sources: tuple[tuple[str, str], ...]) -> Build:
    return Build(id=f"debian-13-{desktop}-amd64", desktop=desktop, distro="debian", release="13", arch="amd64",
                 format="deb", tag="compositor-v1", asset=asset, sha256=sha256, requires=requires,
                 sources=tuple(Source(name, digest) for name, digest in sources), status="qualified")


# Used only when no manifest file is shipped next to the code; mirrors compositor-manifest.json.
BUILTIN: tuple[Build, ...] = (
    _qualified("gnome", "native-window-control-gnome_0.1.experimental2_amd64.deb",
               "9e0b85f3b0beead9999b55ef16aa38c46f47ca634440ff6deb2027f3bf8e8d68",
               (("gnome-shell", "48.7-0+deb13u2"), ("libmutter-16-0", "48.7-0+deb13u1")),
               (("mutter_48.7-0+deb13u1.dsc", "65ccc1a12e1ebe34f17b1d8338ee7692a0b3fce58cce45a62c96e4dacb9223e2"),
                ("mutter_48.7.orig.tar.xz", "ec102aa3cbb0e39001206627aca3055314555f70609de5e6c2b7efcd1fa90f20"),
                ("mutter_48.7-0+deb13u1.debian.tar.xz",
                 "0d39be3958b81b0832dc3eea40f5b3c3d8575cc17ecb8fb98e46bcbaf7b68952"))),
    _qualified("kde", "native-window-control-kde_0.1.experimental2_amd64.deb",
               "f484bf3937ffb79532631eda2c957b0accc7fae0612046e8356a715125e408fe",
               (("kwin-wayland", "4:6.3.6-1+deb13u1"), ("libkwin6", "4:6.3.6-1+deb13u1")),
               (("kwin_6.3.6-1+deb13u1.dsc", "d669483d24acc6f4ae93544dc008a864a47223e8278e72351c11c2714e370023"),
                ("kwin_6.3.6.orig.tar.xz", "27f2205f06d58f1d1f480d2a94ae24022c2f95b9c1fdc5a549f8e143713fce12"),
                ("kwin_6.3.6.orig.tar.xz.asc", "d5828ad8ac94bfdf10a7bc8e05a335064d3be3e548cf86fbcb89e645aa4b35eb"),
                ("kwin_6.3.6-1+deb13u1.debian.tar.xz",
                 "90e678b292f0017a47362cb4876c99516d5e18148bcda728d68f773bfcac8e84"))),
)
