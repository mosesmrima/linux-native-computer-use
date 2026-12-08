#!/usr/bin/env python3
"""Restore qualified binary inputs and their corresponding sources for a release build."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
URL = "https://registry.npmjs.org/linux-native-computer-use/-/linux-native-computer-use-0.1.0.tgz"
SHA256 = "58eafbdb3b399f1d2c5adafbab1e3cee802a950b93b41de30a7fab4aac907d8e"
KIT = "package/kit/"
# The patches the qualified Debian 13 amd64 libraries were built from; they can never change.
QUALIFIED_PATCHES = ("native/mutter-window-control/mutter-48.7.patch",
                     "native/kwin-window-control/kwin-6.3.6.patch",
                     "native/gtk-window-identity/gtk-4.18.6.patch")
# Reviewed edits to packaging, helper and docs inputs that leave the qualified libraries unchanged
# (the qualified packages stay pinned by native-packages.sha256). Any further edit fails again.
# 0.4.0: per-distro recipes in package-compositor, exact-version check in the session helper,
# KWIN_REQUIRED_VERSION (default 6.3.6, as before) in the plugin CMakeLists, build docs.
REVIEWED_CHANGES = {
    "docs/compositor-login.md": "02a69022970430ee1f14b3f9f23fb21d5f24733ae81359b2f5b978ee7cd32df6",
    "integrations/package-compositor": "a6ef52c704623e097a8df6e9785f7f3892780281a7f2062bfc0d35c9e1429244",
    "integrations/window-control-session": "14e72feb42bd1f24a06bbdf867ac54b0eb1f185dd01bc17b71151b66b92c6398",
    "native/kwin-window-control/CMakeLists.txt": "675663c063d2bcafbc399153728c79cf6c59084ea23531c94eb2205013175205",
}


def native_input(path):
    return (path.startswith(("native/mutter-window-control/", "native/kwin-window-control/",
                             "native/gtk-window-identity/")) and "/tests/" not in path
            or path in ("integrations/package-compositor", "integrations/window-control-session",
                        "docs/compositor-login.md"))


def recipe_ports():
    """Port patches for other distro releases: new files that the qualified builds never used."""
    recipes = json.loads((ROOT / "integrations/release/compositor-builds.json").read_text())["recipes"]
    return frozenset(item["patch"] for item in recipes) - frozenset(QUALIFIED_PATCHES)


def check_native_inputs(shipped, current, *, ports, reviewed):
    """Refuse to pair changed compositor code or packaging with the old prebuilt libraries."""
    if not set(shipped) <= set(current) or not set(current) - set(shipped) <= ports:
        raise SystemExit("Native source inventory changed; rebuild and qualify the native inputs")
    for path, content in sorted(shipped.items()):
        if current[path] == content:
            continue
        if path in QUALIFIED_PATCHES or hashlib.sha256(current[path]).hexdigest() != reviewed.get(path):
            raise SystemExit(f"Rebuild and qualify the native inputs before publishing changes to {path}")


def main():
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
            # Do not pair changed compositor code or packaging with old prebuilt libraries.
            prefix = KIT + "project/"
            shipped = {m.name[len(prefix):]: archive.extractfile(m).read() for m in archive
                       if m.isfile() and m.name.startswith(prefix) and native_input(m.name[len(prefix):])}
            tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
            current = {path: (ROOT / path).read_bytes() for path in tracked if native_input(path)}
            check_native_inputs(shipped, current, ports=recipe_ports(), reviewed=REVIEWED_CHANGES)
            # Only copy files explicitly named in the release manifests.
            for manifest, folder, destination in (
                ("native-packages.sha256", "packages", ROOT / "dist"),
                ("debian-sources.sha256", "source", target),
            ):
                destination.mkdir(parents=True, exist_ok=True)
                for line in (ROOT / "integrations/release" / manifest).read_text().splitlines():
                    digest, name = line.split()
                    content = archive.extractfile(KIT + folder + "/" + name).read()
                    if hashlib.sha256(content).hexdigest() != digest:
                        raise SystemExit(f"Digest mismatch for {name}")
                    (destination / name).write_bytes(content)
            vendor = "agent-desktop-v1.4.0-x86_64-unknown-linux-gnu.tar.gz"
            (target / vendor).write_bytes(archive.extractfile(KIT + "vendor/" + vendor).read())
    subprocess.run([ROOT / "integrations/package-release", target, target / vendor], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
