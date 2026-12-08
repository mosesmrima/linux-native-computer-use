#!/usr/bin/env python3
"""Emit CycloneDX inventories from the actual release files.

    sbom.py KIT                                    the npm kit (what the npm package ships)
    sbom.py --compositor DIR --tag compositor-vN   a compositor GitHub Release asset set
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "mosesmrima/linux-native-computer-use"


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def hashed(kind, name, version, path, ref=None):
    return {"type": kind, "name": name, "version": version, "bom-ref": ref or path.name,
            "hashes": [{"alg": "SHA-256", "content": sha256(path)}]}


def document(root, components):
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"component": root}, "components": components,
            "dependencies": [{"ref": root["bom-ref"], "dependsOn": [c["bom-ref"] for c in components]}]}


def vendor_component(vendor):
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
    return item


def inventory(kit):
    """The npm package: the CLI and kit, whose only third-party binary is the agent-desktop archive."""
    package = json.loads((ROOT / "integrations/npm/package.json").read_text())
    npm = f"pkg:npm/{package['name']}@{package['version']}"
    root = {"type": "application", "name": package["name"], "version": package["version"],
            "bom-ref": npm, "purl": npm, "licenses": [{"license": {"id": package["license"]}}]}
    return document(root, [vendor_component(v) for v in sorted((kit / "vendor").glob("*.tar.gz"))])


def deb_component(path, build):
    def field(key):
        return subprocess.check_output(["dpkg-deb", "-f", path, key], text=True).strip()
    name, version, arch = (field(key) for key in ("Package", "Version", "Architecture"))
    item = hashed("library", name, version, path)
    item["purl"] = f"pkg:deb/{build['distro']}/{name}@{quote(version, safe='')}?arch={arch}"
    item["properties"] = [{"name": "debian:Depends", "value": field("Depends")},
                          {"name": "native-window-control:build", "value": build["id"]},
                          {"name": "native-window-control:status", "value": build["status"]}]
    return item


def package_component(path, build):
    if build["format"] == "deb":
        return deb_component(path, build)
    item = hashed("library", path.name, build["tag"], path)
    item["properties"] = [{"name": "native-window-control:build", "value": build["id"]},
                          {"name": "native-window-control:status", "value": build["status"]}]
    return item


def compositor_inventory(folder, manifest, tag):
    """A compositor-vN release: every package plus the corresponding source files next to it."""
    root = {"type": "application", "name": "native-window-control-compositor", "version": tag,
            "bom-ref": f"pkg:github/{REPOSITORY}@{tag}", "purl": f"pkg:github/{REPOSITORY}@{tag}",
            "licenses": [{"expression": "GPL-2.0-or-later AND GPL-3.0-or-later"}]}
    builds = [b for b in manifest["builds"] if b["tag"] == tag]
    served = {}
    for build in builds:
        for source in build["sources"]:
            served.setdefault(source["asset"], []).append(build["id"])
    components, seen = [], set()
    for build in builds:
        components.append(package_component(folder / build["asset"], build))
        for source in build["sources"]:
            if source["asset"] in seen:
                continue
            seen.add(source["asset"])
            item = hashed("file", source.get("file", source["asset"]), tag, folder / source["asset"])
            item["properties"] = [{"name": "native-window-control:corresponding-source-for",
                                   "value": ", ".join(served[source["asset"]])}]
            components.append(item)
    if not components:
        raise SystemExit(f"No builds with tag {tag} in the manifest")
    return document(root, components)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", type=Path, help="extracted npm kit, or the compositor asset directory")
    parser.add_argument("--compositor", action="store_true")
    parser.add_argument("--tag", help="compositor-vN (with --compositor)")
    parser.add_argument("--manifest", type=Path, default=ROOT / "integrations/release/compositor-manifest.json")
    args = parser.parse_args(argv)
    if args.compositor:
        if not args.tag:
            parser.error("--compositor needs --tag")
        result = compositor_inventory(args.path, json.loads(args.manifest.read_text()), args.tag)
    else:
        result = inventory(args.path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    sys.exit(main())
