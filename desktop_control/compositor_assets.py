"""Find, download and verify the patched compositor build that matches this machine.

Compositor packages and their corresponding sources are GitHub Release assets of this project
(tags ``compositor-vN``). The npm package ships only ``compositor-manifest.json``, which pins every
asset by SHA-256. Downloads use HTTPS only, land in a private cache directory and are verified
before anything else touches them.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = 1
MANIFEST_NAME = "compositor-manifest.json"
ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")  # survives GitHub's asset renaming
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~+-]*\Z")  # local name; Debian uses ~ and +
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
TAG = re.compile(r"compositor-v(?:[1-9][0-9]*|PENDING)\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9._-]*\Z")
CHOICES = {
    "desktop": ("gnome", "kde"),
    "distro": ("debian", "ubuntu", "fedora"),
    "arch": ("amd64", "arm64"),
    "format": ("deb", "rpm"),
    "status": ("qualified", "experimental"),
}
DEBIAN_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
MAX_ASSET_BYTES = 1 << 30
TIMEOUT = 60
CHUNK = 1 << 16

VersionOf = Callable[[str], "str | None"]
Opener = Callable[..., Any]


class CompositorAssetError(Exception):
    """The manifest, the machine or a download does not allow a verified compositor install."""


@dataclass(frozen=True)
class Asset:
    name: str  # release asset name (the URL path component)
    sha256: str
    file: str  # local file name, e.g. the Debian name a .dsc refers to


@dataclass(frozen=True)
class Build:
    id: str
    desktop: str
    distro: str
    release: str
    arch: str
    format: str
    tag: str
    package: Asset
    requires: tuple[tuple[str, str], ...]
    sources: tuple[Asset, ...]
    status: str


@dataclass(frozen=True)
class Manifest:
    repository: str
    builds: tuple[Build, ...]

    def build(self, build_id: str) -> Build:
        for build in self.builds:
            if build.id == build_id:
                return build
        raise CompositorAssetError(f"No compositor build {build_id!r} in the manifest")


@dataclass(frozen=True)
class Host:
    distro: str
    release: str
    arch: str


@dataclass(frozen=True)
class FetchedBuild:
    build: Build
    package: Path
    sources: tuple[Path, ...]


# -- manifest ---------------------------------------------------------------------------------------

def github_asset_name(file: str) -> str:
    """The name GitHub keeps for an uploaded file: characters outside [A-Za-z0-9._-] become dots."""
    return re.sub(r"[^A-Za-z0-9._-]", ".", file)


def _text(data: Mapping[str, Any], key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise CompositorAssetError(f"{where}: missing or empty string field {key!r}")
    return value


def _matching(value: str, pattern: re.Pattern[str], what: str, where: str) -> str:
    if not pattern.match(value):
        raise CompositorAssetError(f"{where}: invalid {what} {value!r}")
    return value


def _asset(data: Any, where: str) -> Asset:
    if not isinstance(data, Mapping):
        raise CompositorAssetError(f"{where}: expected an object")
    name = _matching(_text(data, "asset", where), ASSET_NAME, "asset name", where)
    sha = _matching(_text(data, "sha256", where), SHA256, "sha256", where)
    file = data.get("file", name)
    if not isinstance(file, str):
        raise CompositorAssetError(f"{where}: invalid file name")
    return Asset(name, sha, _matching(file, FILE_NAME, "file name", where))


def _requires(data: Any, where: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(data, Mapping) or not all(
            isinstance(k, str) and k and isinstance(v, str) and v for k, v in data.items()):
        raise CompositorAssetError(f"{where}: requires must map package names to exact versions")
    return tuple(sorted(data.items()))


def _build(data: Any, index: int) -> Build:
    where = f"builds[{index}]"
    if not isinstance(data, Mapping):
        raise CompositorAssetError(f"{where}: expected an object")
    choices = {}
    for key, allowed in CHOICES.items():
        value = _text(data, key, where)
        if value not in allowed:
            raise CompositorAssetError(f"{where}: {key} must be one of {', '.join(allowed)}")
        choices[key] = value
    sources = data.get("sources")
    if not isinstance(sources, list):
        raise CompositorAssetError(f"{where}: sources must be a list")
    return Build(
        id=_text(data, "id", where), release=_text(data, "release", where),
        tag=_matching(_text(data, "tag", where), TAG, "tag", where),
        package=_asset(data, where), requires=_requires(data.get("requires"), where),
        sources=tuple(_asset(s, f"{where}.sources[{i}]") for i, s in enumerate(sources)), **choices)


def parse_manifest(data: Any) -> Manifest:
    if not isinstance(data, Mapping) or data.get("schema") != SCHEMA:
        raise CompositorAssetError(f"Unsupported compositor manifest (schema must be {SCHEMA})")
    repository = _matching(_text(data, "repository", "manifest"), REPOSITORY, "repository", "manifest")
    entries = data.get("builds")
    if not isinstance(entries, list):
        raise CompositorAssetError("manifest: builds must be a list")
    builds = tuple(_build(item, i) for i, item in enumerate(entries))
    ids = [b.id for b in builds]
    if len(set(ids)) != len(ids):
        raise CompositorAssetError("manifest: duplicate build ids")
    return Manifest(repository, builds)


def load_manifest(path: Path) -> Manifest:
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise CompositorAssetError(f"Cannot read {path}: {error}") from None
    return parse_manifest(data)


def find_manifest(start: Path) -> Path:
    """Locate the manifest from a kit (kit/compositor-manifest.json) or a source checkout."""
    start = Path(start).resolve()
    for base in (start, *start.parents):
        for candidate in (base / MANIFEST_NAME, base / "integrations/release" / MANIFEST_NAME):
            if candidate.is_file():
                return candidate
    raise CompositorAssetError(f"{MANIFEST_NAME} not found near {start}")


# -- host -------------------------------------------------------------------------------------------

def debian_arch(machine: str) -> str | None:
    return DEBIAN_ARCH.get(machine)


def _dpkg_arch() -> str | None:
    try:
        return subprocess.check_output(["dpkg", "--print-architecture"], text=True,
                                       stderr=subprocess.DEVNULL, timeout=5).strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _os_release(path: Path) -> dict[str, str]:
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


def detect_host(os_release: Path = Path("/etc/os-release"),
                dpkg_arch: Callable[[], str | None] = _dpkg_arch,
                machine: Callable[[], str] = platform.machine) -> Host:
    release = _os_release(os_release)
    raw = machine()
    arch = dpkg_arch() or debian_arch(raw) or raw
    return Host(release.get("ID", ""), release.get("VERSION_ID", ""), arch)


def dpkg_version(package: str) -> str | None:
    try:
        output = subprocess.check_output(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", package],
                                         text=True, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return output.split(" ", 1)[1] if output.startswith("installed ") else None


# -- selection --------------------------------------------------------------------------------------

def select_builds(manifest: Manifest, host: Host, desktop: str | None = None) -> list[Build]:
    return [b for b in manifest.builds
            if (b.distro, b.release, b.arch) == (host.distro, host.release, host.arch)
            and desktop in (None, b.desktop)]


def unmet_requirements(build: Build, version_of: VersionOf) -> list[tuple[str, str, str | None]]:
    unmet = []
    for package, required in build.requires:
        found = version_of(package)
        if found != required:
            unmet.append((package, required, found))
    return unmet


def choose_build(manifest: Manifest, host: Host, desktop: str | None, version_of: VersionOf) -> Build:
    candidates = select_builds(manifest, host, desktop)
    if not candidates:
        wanted = f"{host.distro or 'unknown'} {host.release or '?'} {host.arch}"
        raise CompositorAssetError(f"No compositor build for {wanted}"
                                   + (f" ({desktop})" if desktop else "")
                                   + ". Agent commands still work without compositor mode.")
    if len(candidates) == 1:
        return candidates[0]
    ready = [b for b in candidates if not unmet_requirements(b, version_of)]
    if len(ready) == 1:
        return ready[0]
    names = ", ".join(sorted({b.desktop for b in candidates}))
    raise CompositorAssetError(f"Several compositor builds fit this machine ({names}); choose one with --desktop")


def describe(manifest: Manifest, host: Host, version_of: VersionOf) -> list[str]:
    lines = []
    for build in manifest.builds:
        if build not in select_builds(manifest, host):
            state = "other machine"
        else:
            unmet = unmet_requirements(build, version_of)
            state = "ready" if not unmet else "needs " + ", ".join(
                f"{name} {want} (installed: {have or 'none'})" for name, want, have in unmet)
        lines.append(f"{build.id:<26} {build.status:<12} {build.tag:<16} {state}")
    return lines


# -- downloads --------------------------------------------------------------------------------------

def asset_url(repository: str, tag: str, asset: str) -> str:
    return (f"https://github.com/{repository}/releases/download/"
            f"{urllib.parse.quote(tag, safe='')}/{urllib.parse.quote(asset, safe='')}")


def cache_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = Path(env["XDG_CACHE_HOME"]) if env.get("XDG_CACHE_HOME") else Path(env.get("HOME") or Path.home()) / ".cache"
    return private_dir(base / "native-linux-computer-use" / "compositor")


def private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise CompositorAssetError(f"Refusing to use {path}: it is a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if info.st_uid != os.getuid():
        raise CompositorAssetError(f"Refusing to use {path}: owned by another user")
    path.chmod(0o700)
    return path


class HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise CompositorAssetError(f"Refusing a redirect away from HTTPS: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_opener(url: str, timeout: float) -> Any:
    return urllib.request.build_opener(HttpsOnlyRedirects).open(url, timeout=timeout)


def _require_https(url: str) -> None:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise CompositorAssetError(f"Refusing a download that is not HTTPS: {url}")


def _sha256_of(path: Path) -> str:
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def _stream(response: Any, output: Any) -> str:
    digest, size = hashlib.sha256(), 0
    while chunk := response.read(CHUNK):
        size += len(chunk)
        if size > MAX_ASSET_BYTES:
            raise CompositorAssetError(f"Download is larger than {MAX_ASSET_BYTES} bytes")
        digest.update(chunk)
        output.write(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, sha256: str, opener: Opener = default_opener) -> Path:
    """Download url to destination unless a verified copy is already there."""
    _require_https(url)
    if destination.is_file() and not destination.is_symlink() and _sha256_of(destination) == sha256:
        return destination
    descriptor, temporary = tempfile.mkstemp(prefix=".partial-", dir=destination.parent)
    try:
        try:
            with os.fdopen(descriptor, "wb") as output, opener(url, timeout=TIMEOUT) as response:
                _require_https(response.geturl())
                actual = _stream(response, output)
        except OSError as error:  # includes urllib's HTTPError and URLError
            raise CompositorAssetError(f"Download failed for {url}: {error}. Is the release published "
                                       "and is the network reachable?") from None
        if actual != sha256:
            raise CompositorAssetError(f"SHA-256 mismatch for {url}: expected {sha256}, got {actual}")
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return destination


def fetch_build(build: Build, repository: str, cache: Path, include_sources: bool = False,
                opener: Opener = default_opener) -> FetchedBuild:
    if not TAG.match(build.tag) or build.tag.endswith("PENDING"):
        raise CompositorAssetError(f"{build.id} is not published yet (tag {build.tag})")
    folder = private_dir(Path(cache) / build.tag)

    def get(asset: Asset) -> Path:
        return download(asset_url(repository, build.tag, asset.name), folder / asset.file, asset.sha256, opener)

    package = get(build.package)
    sources: Iterable[Asset] = build.sources if include_sources else ()
    return FetchedBuild(build, package, tuple(get(asset) for asset in sources))
