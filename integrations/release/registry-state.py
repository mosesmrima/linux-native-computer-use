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
    with path.open("rb") as package:
        integrity = "sha512-" + base64.b64encode(hashlib.file_digest(package, "sha512").digest()).decode()
    if registry["versions"][version]["dist"]["integrity"] != integrity:
        sys.exit("Published version has different contents. Bump the version and regenerate the BOM.")
    print("existing")
else:
    latest = registry["dist-tags"]["latest"]
    if tuple(map(int, version.split("."))) <= tuple(map(int, latest.split("."))):
        sys.exit("Version must advance the public latest tag")
    print("new")
