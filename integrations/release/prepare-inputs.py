#!/usr/bin/env python3
"""Restore qualified binary inputs and their corresponding sources for a release build."""
import hashlib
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


def native_input(path):
    return (path.startswith(("native/mutter-window-control/", "native/kwin-window-control/",
                             "native/gtk-window-identity/")) and "/tests/" not in path
            or path in ("integrations/package-compositor", "integrations/window-control-session",
                        "docs/compositor-login.md"))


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
            shipped = {m.name[len(prefix):] for m in archive if m.isfile() and m.name.startswith(prefix)
                       and native_input(m.name[len(prefix):])}
            tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
            current = {path for path in tracked if native_input(path)}
            if current != shipped:
                raise SystemExit("Native source inventory changed; rebuild and qualify the native inputs")
            for path in sorted(shipped):
                if archive.extractfile(prefix + path).read() != (ROOT / path).read_bytes():
                    raise SystemExit(f"Rebuild and qualify the native inputs before publishing changes to {path}")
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
