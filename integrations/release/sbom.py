#!/usr/bin/env python3
"""Emit the CycloneDX inventory from the actual release files."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]


def hashed(kind, name, version, path):
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {"type": kind, "name": name, "version": version, "bom-ref": path.name,
            "hashes": [{"alg": "SHA-256", "content": digest}]}


def inventory(kit):
    package = json.loads((ROOT / "integrations/npm/package.json").read_text())
    npm = f"pkg:npm/{package['name']}@{package['version']}"
    root = {"type": "application", "name": package["name"], "version": package["version"],
            "bom-ref": npm, "purl": npm, "licenses": [{"license": {"id": package["license"]}}]}
    components = []
    for path in sorted((kit / "packages").glob("*.deb")):
        def field(key):
            return subprocess.check_output(["dpkg-deb", "-f", path, key], text=True).strip()
        name, version, arch = (field(key) for key in ("Package", "Version", "Architecture"))
        item = hashed("library", name, version, path)
        item["purl"] = f"pkg:deb/{name}@{quote(version, safe='')}?arch={arch}"
        item["properties"] = [{"name": "debian:Depends", "value": field("Depends")}]
        components.append(item)
    vendor, = (kit / "vendor").glob("*.tar.gz")
    name = "agent-desktop"
    version = vendor.name.split("-v")[1].split("-")[0]
    item = hashed("application", name, version, vendor)
    item["purl"] = f"pkg:github/vercel-labs/{name}@v{version}"
    item["licenses"] = [{"license": {"id": "Apache-2.0"}}]
    item["components"] = []
    with tarfile.open(vendor) as archive:
        for member in sorted((m for m in archive if m.isfile()), key=lambda m: m.name):
            digest = hashlib.file_digest(archive.extractfile(member), "sha256").hexdigest()
            item["components"].append({"type": "file", "name": member.name,
                                       "hashes": [{"alg": "SHA-256", "content": digest}]})
    components.append(item)
    for path in sorted((kit / "source").iterdir()):
        name, release = path.name.split("_", 1)
        version = release.split(".orig.")[0].split(".debian.")[0].removesuffix(".dsc")
        components.append(hashed("file", path.name, version, path))
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"component": root}, "components": components,
            "dependencies": [{"ref": npm, "dependsOn": [c["bom-ref"] for c in components]}]}


if __name__ == "__main__":
    print(json.dumps(inventory(Path(sys.argv[1])), indent=2))
