#!/usr/bin/env python3
"""Compositor build recipes: pinned distro sources, our patch and exact runtime requirements.

Subcommands (run inside the build container):
  env --desktop D               shell assignments describing this distro's recipe
  verify-sources --desktop D DIR  every pinned source file present with its sha256, nothing else
  fragment --desktop D --arch A --deb FILE   manifest fragment (SHARED CONTRACT, status experimental)
  merge [--manifest M] FILE...  combine fragments into one validated list, minus builds M lists
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from desktop_control.compositor_builds import (  # noqa: E402
    PENDING_TAG, ManifestError, load_manifest, parse_builds, release_asset_name)

RECIPES = ROOT / "integrations/release/compositor-builds.json"
COMPONENT = {"gnome": "mutter", "kde": "kwin"}


@dataclass(frozen=True)
class Recipe:
    distro: str
    release: str
    desktop: str
    image: str
    source: str
    version: str
    upstream: str
    patch: str
    dev_package: str
    copyright_package: str
    package_version: str
    requires: tuple[tuple[str, str], ...]
    sources: tuple[tuple[str, str], ...]

    @property
    def package(self) -> str:
        return f"native-window-control-{self.desktop}"

    def build_id(self, arch: str) -> str:
        return f"{self.distro}-{self.release}-{self.desktop}-{arch}"

    def deb_name(self, arch: str) -> str:
        return f"{self.package}_{self.package_version}_{arch}.deb"

    def asset_name(self, arch: str) -> str:
        """The release asset name (GitHub turns "~" into "."); CI uploads the package under it."""
        return release_asset_name(self.deb_name(arch))

    def depends(self, extra: tuple[str, ...]) -> str:
        return ", ".join([*(f"{name} (= {version})" for name, version in self.requires), *extra])


def load_recipes(path: Path = RECIPES) -> tuple[Recipe, ...]:
    data = json.loads(path.read_text())
    if data.get("schema") != 1:
        raise ValueError(f"{path}: schema must be 1")
    base = data["package_version"]
    return tuple(Recipe(
        distro=item["distro"], release=item["release"], desktop=item["desktop"], image=item["image"],
        source=item["source"], version=item["version"], upstream=item["upstream"], patch=item["patch"],
        dev_package=item["dev_package"], copyright_package=item["copyright_package"],
        package_version=base + item["version_suffix"], requires=tuple(item["requires"].items()),
        sources=tuple((source["asset"], source["sha256"]) for source in item["sources"]))
        for item in data["recipes"])


def find_recipe(distro: str, release: str, desktop: str, recipes: tuple[Recipe, ...] | None = None) -> Recipe:
    for recipe in recipes if recipes is not None else load_recipes():
        if (recipe.distro, recipe.release, recipe.desktop) == (distro, release, desktop):
            return recipe
    raise LookupError(f"No compositor recipe for {distro} {release} {desktop}")


def os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    pairs = (line.partition("=") for line in path.read_text().splitlines())
    return {key: value.strip('"') for key, sep, value in pairs if sep}


def host_recipe(desktop: str, release_file: Path = Path("/etc/os-release")) -> Recipe:
    info = os_release(release_file)
    return find_recipe(info.get("ID", ""), info.get("VERSION_ID", ""), desktop)


def shell_env(recipe: Recipe) -> str:
    values = {"RECIPE_SOURCE": recipe.source, "RECIPE_VERSION": recipe.version, "RECIPE_UPSTREAM": recipe.upstream,
              "RECIPE_PATCH": recipe.patch, "RECIPE_DEV_PACKAGE": recipe.dev_package,
              "RECIPE_COPYRIGHT_PACKAGE": recipe.copyright_package,
              "RECIPE_SOURCE_FILES": " ".join(name for name, _ in recipe.sources)}
    return "".join(f"{key}={shlex.quote(value)}\n" for key, value in values.items())


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_sources(recipe: Recipe, directory: Path) -> list[Path]:
    expected = dict(recipe.sources)
    present = {path.name for path in directory.iterdir() if path.is_file()}
    if present != set(expected):
        raise ValueError(f"source files differ from the recipe: missing {sorted(set(expected) - present)}, "
                         f"unexpected {sorted(present - set(expected))}")
    for name, digest in expected.items():
        actual = sha256(directory / name)
        if actual != digest:
            raise ValueError(f"{name}: sha256 {actual} does not match pinned {digest}")
    return [directory / name for name in expected]


def fragment(recipe: Recipe, arch: str, deb: Path) -> list[dict[str, object]]:
    if deb.name != recipe.asset_name(arch):
        raise ValueError(f"{deb.name} is not the expected release asset {recipe.asset_name(arch)}")
    entry = {"id": recipe.build_id(arch), "desktop": recipe.desktop, "distro": recipe.distro,
             "release": recipe.release, "arch": arch, "format": "deb", "tag": PENDING_TAG,
             "asset": deb.name, "sha256": sha256(deb), "requires": dict(recipe.requires),
             "sources": [{"asset": name, "sha256": digest} for name, digest in recipe.sources],
             "status": "experimental"}
    parse_builds([entry], pending=True)
    return [entry]


def merge(fragments: list[list[Mapping[str, object]]], manifest: Path | None = None) -> list[Mapping[str, object]]:
    """Combine fragments; with `manifest`, drop rebuilds of builds it already lists.

    A rebuild has the same id and file name as the published build but different bytes, so it must
    never replace a published (possibly qualified) asset.
    """
    known = {build.id for build in load_manifest(manifest)} if manifest else set()
    entries = (entry for items in fragments for entry in items)
    kept = [entry for entry in entries if str(entry["id"]) not in known]
    for build_id in sorted({str(entry["id"]) for items in fragments for entry in items} & known):
        print(f"compositor_recipes: skipping {build_id}: already published in {manifest}", file=sys.stderr)
    merged = sorted(kept, key=lambda entry: str(entry["id"]))
    parse_builds(merged, pending=True)
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    env = commands.add_parser("env")
    env.add_argument("--desktop", choices=COMPONENT, required=True)
    verify = commands.add_parser("verify-sources")
    verify.add_argument("--desktop", choices=COMPONENT, required=True)
    verify.add_argument("directory", type=Path)
    frag = commands.add_parser("fragment")
    frag.add_argument("--desktop", choices=COMPONENT, required=True)
    frag.add_argument("--arch", choices=("amd64", "arm64"), required=True)
    frag.add_argument("--deb", type=Path, required=True)
    combine = commands.add_parser("merge")
    combine.add_argument("--manifest", type=Path, help="drop builds this published manifest already lists")
    combine.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "merge":
            fragments = [json.loads(path.read_text()) for path in args.files]
            print(json.dumps(merge(fragments, args.manifest), indent=2))
            return 0
        recipe = host_recipe(args.desktop)
        if args.command == "env":
            print(shell_env(recipe), end="")
        elif args.command == "verify-sources":
            verify_sources(recipe, args.directory)
        else:
            print(json.dumps(fragment(recipe, args.arch, args.deb), indent=2))
    except (OSError, ValueError, LookupError, ManifestError, KeyError) as error:
        parser.exit(1, f"compositor_recipes: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
