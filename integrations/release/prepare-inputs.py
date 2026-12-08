#!/usr/bin/env python3
"""Restore the pinned binary inputs for a release build from the published 0.1.0 baseline.

Without options this restores the agent-desktop archive and assembles the npm kit, which no longer
contains compositor packages. With --compositor it also restores the qualified compositor packages
(into dist/), their Debian sources and the project's native sources (into build/release-inputs/)
for integrations/release/compositor-release. The project source tarball is written from the baseline
archive itself, so it always corresponds to the baseline packages, whatever the checkout's native/
now contains (changed native code needs a new compositor-vN build instead).
"""
import argparse
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
URL = "https://registry.npmjs.org/linux-native-computer-use/-/linux-native-computer-use-0.1.0.tgz"
SHA256 = "58eafbdb3b399f1d2c5adafbab1e3cee802a950b93b41de30a7fab4aac907d8e"
KIT = "package/kit/"
VENDOR = "agent-desktop-v1.4.0-x86_64-unknown-linux-gnu.tar.gz"
PROJECT_SOURCE = "native-window-control-project-source_0.1.experimental2.tar"
PROJECT_PREFIX = "native-window-control-project-source/"


def native_input(path):
    return (path.startswith(("native/mutter-window-control/", "native/kwin-window-control/",
                             "native/gtk-window-identity/")) and "/tests/" not in path
            or path in ("integrations/package-compositor", "integrations/window-control-session",
                        "docs/compositor-login.md"))


def checkout_bytes(path):
    """The checkout's copy of a native input, or None when it no longer exists."""
    try:
        return (ROOT / path).read_bytes()
    except OSError:
        return None


def baseline_native_paths(archive, checkout=checkout_bytes):
    """The native inputs the qualified packages were built from, read from the baseline archive.

    The compositor-v1 assets pair the baseline packages with these baseline sources (written into the
    project source tarball), so later native/ changes in the checkout do not break correspondence;
    they only need a new compositor-vN build.
    """
    prefix = KIT + "project/"
    shipped = sorted(m.name[len(prefix):] for m in archive if m.isfile() and m.name.startswith(prefix)
                     and native_input(m.name[len(prefix):]))
    changed = [path for path in shipped if archive.extractfile(prefix + path).read() != checkout(path)]
    if changed:
        print(f"Note: {len(changed)} native input(s) in the checkout differ from the compositor-v1 baseline; "
              "the assets carry the baseline sources. Changed native code needs a new compositor-vN build.",
              file=sys.stderr)
    return shipped


def write_project_source(archive, paths, destination):
    """Write the exact project sources the qualified binaries were built from, reproducibly."""
    with tarfile.open(destination, "w", format=tarfile.GNU_FORMAT) as output:
        for path in paths:
            member = archive.getmember(KIT + "project/" + path)
            data = archive.extractfile(member).read()
            info = tarfile.TarInfo(PROJECT_PREFIX + path)
            info.size, info.mode, info.mtime = len(data), 0o755 if member.mode & 0o111 else 0o644, 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            output.addfile(info, io.BytesIO(data))


def copy_pinned(archive, manifest, folder, destination):
    """Only copy files explicitly named in the release manifests."""
    destination.mkdir(parents=True, exist_ok=True)
    for line in (ROOT / "integrations/release" / manifest).read_text().splitlines():
        digest, name = line.split()
        content = archive.extractfile(KIT + folder + "/" + name).read()
        if hashlib.sha256(content).hexdigest() != digest:
            raise SystemExit(f"Digest mismatch for {name}")
        (destination / name).write_bytes(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compositor", action="store_true",
                        help="also restore the compositor packages and corresponding sources")
    args = parser.parse_args()
    target = ROOT / "build/release-inputs"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as package:
        with urlopen(URL, timeout=120) as response:
            shutil.copyfileobj(response, package)
        package.seek(0)
        if hashlib.file_digest(package, "sha256").hexdigest() != SHA256:
            raise SystemExit("Native input package digest mismatch")
        package.seek(0)
        with tarfile.open(fileobj=package, mode="r:gz") as archive:
            if args.compositor:
                paths = baseline_native_paths(archive)
                copy_pinned(archive, "native-packages.sha256", "packages", ROOT / "dist")
                copy_pinned(archive, "debian-sources.sha256", "source", target)
                write_project_source(archive, paths, target / PROJECT_SOURCE)
            (target / VENDOR).write_bytes(archive.extractfile(KIT + "vendor/" + VENDOR).read())
    subprocess.run([ROOT / "integrations/package-release", target / VENDOR], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
