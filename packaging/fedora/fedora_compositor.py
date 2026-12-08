"""Pure helpers for the Fedora compositor packages: pins, names, spec edits and manifest fragments.

Nothing here touches the network or runs a build. build-compositor does that inside a fedora:42
container and uses these functions for every decision that can be unit tested.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Mapping

ARCHES = MappingProxyType({"x86_64": "amd64", "aarch64": "arm64"})
DESKTOPS = ("gnome", "kde")
LIBDIR = "/usr/lib64/native-window-control"
PENDING_TAG = "compositor-vPENDING"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")


class PackagingError(RuntimeError):
    """A pin, input file or build output does not match what the package requires."""


@dataclass(frozen=True)
class DesktopPin:
    component: str
    srpm: str
    sha256: str
    patches: tuple[str, ...]
    requires: Mapping[str, str]
    license: str
    plugin_patch: str | None = None


@dataclass(frozen=True)
class Pins:
    distro: str
    release: str
    dist: str
    version: str
    rpm_release: str
    srpm_base: str
    desktops: Mapping[str, DesktopPin]
    gtk_check: DesktopPin | None


def _require_file(root: Path, relative: str) -> str:
    if PurePosixPath(relative).is_absolute() or ".." in PurePosixPath(relative).parts or not (root / relative).is_file():
        raise PackagingError(f"Pinned input {relative} is not a file in the repository")
    return relative


def _require_digest(value: str, label: str) -> str:
    if not _HEX64.fullmatch(value or ""):
        raise PackagingError(f"{label} needs a lowercase sha256 digest")
    return value


def _desktop_pin(data: dict, root: Path, label: str) -> DesktopPin:
    plugin = data.get("plugin_patch")
    return DesktopPin(
        component=data.get("component", label),
        srpm=_require_name(data["srpm"]),
        sha256=_require_digest(data["sha256"], data["srpm"]),
        patches=tuple(_require_file(root, patch) for patch in data["patches"]),
        requires=MappingProxyType(dict(data.get("requires", {}))),
        license=data.get("license", ""),
        plugin_patch=_require_file(root, plugin) if plugin else None,
    )


def load_pins(path: Path, root: Path) -> Pins:
    """Read and validate packaging/fedora/fedora-<release>.json."""
    data = json.loads(path.read_text())
    if data.get("schema") != 1 or data.get("distro") != "fedora":
        raise PackagingError(f"{path} is not a schema 1 Fedora pin file")
    if not str(data.get("srpm_base", "")).startswith("https://"):
        raise PackagingError("Source packages must be downloaded over HTTPS")
    desktops = {name: _desktop_pin(data["desktops"][name], root, name) for name in DESKTOPS}
    gtk = data.get("gtk_check")
    return Pins(
        distro="fedora", release=str(data["release"]), dist=data["dist"], version=data["version"],
        rpm_release=data["rpm_release"], srpm_base=data["srpm_base"].rstrip("/"),
        desktops=MappingProxyType(desktops), gtk_check=_desktop_pin(gtk, root, "gtk4") if gtk else None,
    )


def _require_name(name: str) -> str:
    if not _FILE.fullmatch(name or ""):
        raise PackagingError(f"Unsafe file name {name!r}")
    return name


def srpm_url(pins: Pins, srpm: str) -> str:
    """Fedora's archive keeps packages in a directory named after their first letter."""
    name = _require_name(srpm)
    return f"{pins.srpm_base}/{name[0].lower()}/{name}"


def debian_arch(rpm_arch: str) -> str:
    try:
        return ARCHES[rpm_arch]
    except KeyError:
        raise PackagingError(f"Unsupported architecture {rpm_arch}") from None


def package_name(desktop: str) -> str:
    if desktop not in DESKTOPS:
        raise PackagingError(f"Unknown desktop {desktop}")
    return f"native-window-control-{desktop}"


def rpm_filename(pins: Pins, desktop: str, rpm_arch: str) -> str:
    debian_arch(rpm_arch)
    return f"{package_name(desktop)}-{pins.version}-{pins.rpm_release}{pins.dist}.{rpm_arch}.rpm"


def source_tarball_name(pins: Pins, desktop: str) -> str:
    return f"{package_name(desktop)}-{pins.version}-{pins.rpm_release}{pins.dist}-sources.tar.gz"


def inject_patches(spec: str, patches: list[str]) -> str:
    """Return the spec with our patches appended after its last Source/Patch tag.

    Fedora's mutter and kwin specs use %autosetup, which applies every PatchN tag in order and
    with zero fuzz, so our patch lands on top of Fedora's own patches.
    """
    if not re.search(r"^%autosetup\b", spec, re.MULTILINE):
        raise PackagingError("The Fedora spec no longer uses %autosetup; review how patches apply")
    lines = spec.splitlines(keepends=True)
    tags = [i for i, line in enumerate(lines) if re.match(r"(Source|Patch)\d*\s*:", line)]
    if not tags:
        raise PackagingError("The Fedora spec has no Source or Patch tags")
    added = [f"Patch{9001 + i}: {_require_name(Path(patch).name)}\n" for i, patch in enumerate(patches)]
    at = tags[-1] + 1
    return "".join(lines[:at] + added + lines[at:])


def session_config(desktop: str) -> str:
    """The systemd user drop-in that opts one desktop's compositor into the private libraries."""
    private = f"{LIBDIR}/{desktop}"
    lines = ["[Service]", "Environment=NATIVE_WINDOW_CONTROL=1", f"Environment=LD_LIBRARY_PATH={private}"]
    if desktop == "gnome":
        lines.append(f"Environment=GI_TYPELIB_PATH={private}/typelib:/usr/lib64/mutter-16")
    elif desktop == "kde":
        lines.append(f"Environment=QT_PLUGIN_PATH={private}/plugins")
        # Fedora's kwin_wayland carries cap_sys_nice, so ld.so ignores LD_LIBRARY_PATH for it.
        # kwin_wayland_wrapper looks kwin_wayland up on PATH; ours has no file capabilities.
        lines.append(f"Environment=PATH={private}/bin:/usr/local/bin:/usr/bin")
    else:
        raise PackagingError(f"Unknown desktop {desktop}")
    return "\n".join(lines) + "\n"


def rpm_requires(pins: Pins, desktop: str) -> str:
    """Exact runtime Requires: the private library only matches these Fedora builds."""
    exact = [f"{name}%{{?_isa}} = {version}" for name, version in sorted(pins.desktops[desktop].requires.items())]
    tools = ["python3", "systemd"]
    tools += ["python3-gobject"] if desktop == "gnome" else ["/usr/bin/kreadconfig6", "/usr/bin/kwriteconfig6"]
    return ", ".join(exact + tools)


def manifest_fragment(pins: Pins, desktop: str, rpm_arch: str, asset: str, sha256: str,
                      sources: list[dict[str, str]]) -> list[dict]:
    """One build entry for integrations/release/compositor-manifest.json (tag set by the integrator)."""
    arch = debian_arch(rpm_arch)
    for source in sources:
        _require_name(source["asset"])
        _require_digest(source["sha256"], source["asset"])
    return [{
        "id": f"{pins.distro}-{pins.release}-{desktop}-{arch}", "desktop": desktop, "distro": pins.distro,
        "release": pins.release, "arch": arch, "format": "rpm", "tag": PENDING_TAG,
        "asset": _require_name(asset), "sha256": _require_digest(sha256, asset),
        "requires": dict(pins.desktops[desktop].requires), "sources": [dict(item) for item in sources],
        "status": "experimental",
    }]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str) -> str:
    actual = sha256_file(path)
    if actual != expected:
        raise PackagingError(f"{path.name} sha256 is {actual}, expected {expected}")
    return actual


def _collect(root: Path, relative: str) -> list[Path]:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.exists():
        raise PackagingError(f"Source path {relative} is outside the repository or missing")
    if path.is_file():
        return [path]
    return [item for item in path.rglob("*") if item.is_file() and "__pycache__" not in item.parts]


def write_source_tarball(root: Path, paths: list[str], output: Path, prefix: str) -> Path:
    """Write a byte-reproducible tar.gz of repository files (sorted, zero mtimes, root owner)."""
    files = sorted({item for relative in paths for item in _collect(root, relative)})
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in files:
            info = tarfile.TarInfo(f"{prefix}/{path.relative_to(root.resolve()).as_posix()}")
            data = path.read_bytes()
            info.size, info.mtime, info.uid, info.gid = len(data), 0, 0, 0
            info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            archive.addfile(info, io.BytesIO(data))
    with output.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as compressed:
        compressed.write(buffer.getvalue())
    return output


def relocate_cmake(text: str, buildroot: str) -> str:
    """Point KWin's exported CMake targets at the staged build root instead of /usr.

    KWin installs absolute paths into KWinTargets*.cmake. Only KWin's own library and headers
    move; every other dependency stays on the system. Applying it twice changes nothing.
    """
    root = buildroot.rstrip("/")
    return re.sub(r'(?<=[";])/usr/(include/kwin|lib64/libkwin)', lambda m: f"{root}/usr/{m.group(1)}", text)
