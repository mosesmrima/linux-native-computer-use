#!/usr/bin/env python3
"""Report whether an immutable, stable npm version needs publishing."""
import base64
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

root = Path(__file__).resolve().parents[2]
manifest = json.loads((root / "integrations/npm/package.json").read_text())
name, version = manifest["name"], manifest["version"]
if name != "linux-native-computer-use" or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
    sys.exit("Expected the project's package name and a stable release version")
req = Request(f"https://registry.npmjs.org/{name}", headers={"Cache-Control": "no-cache"})
with urlopen(req, timeout=30) as response:
    registry = json.load(response)
if version in registry["versions"]:
    path = root / f"dist/{name}-{version}.tgz"
    if not path.is_file():
        sys.exit(f"Build {path.relative_to(root)} before checking the registry state")
    with path.open("rb") as package:
        integrity = "sha512-" + base64.b64encode(hashlib.file_digest(package, "sha512").digest()).decode()
    if registry["versions"][version]["dist"]["integrity"] != integrity:
        # Shipped files changed without a version bump: keep main green, publish nothing.
        print(f"Shipped files differ from the published {version}. Bump integrations/npm/package.json and regenerate bom.cdx.json to release them.",
              file=sys.stderr)
        print("unreleased")
    else:
        print("existing")
else:
    latest = registry["dist-tags"]["latest"]
    stable = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", latest)
    if stable and tuple(map(int, version.split("."))) <= tuple(map(int, stable.groups())):
        sys.exit("Version must advance the public latest tag")
    print("new")
