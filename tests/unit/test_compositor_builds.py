import json
from pathlib import Path

import pytest

from desktop_control import compositor_builds as cb

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 64


def entry(**overrides):
    base = {"id": "ubuntu-25.04-gnome-arm64", "desktop": "gnome", "distro": "ubuntu", "release": "25.04",
            "arch": "arm64", "format": "deb", "tag": "compositor-v2", "asset": "x.deb", "sha256": SHA,
            "requires": {"gnome-shell": "48.0-1ubuntu1.3", "libmutter-16-0": "48.1-1ubuntu3.1"},
            "sources": [{"asset": "mutter_48.1.orig.tar.xz", "sha256": SHA}], "status": "experimental"}
    return {**base, **overrides}


def manifest(*builds):
    return {"schema": 1, "repository": "mosesmrima/linux-native-computer-use", "builds": list(builds)}


def test_parse_manifest_returns_immutable_builds():
    builds = cb.parse_manifest(manifest(entry()))
    assert len(builds) == 1
    build = builds[0]
    assert build.id == "ubuntu-25.04-gnome-arm64" and build.status == "experimental"
    assert dict(build.requires) == {"gnome-shell": "48.0-1ubuntu1.3", "libmutter-16-0": "48.1-1ubuntu3.1"}
    with pytest.raises(AttributeError):
        build.id = "other"  # type: ignore[misc]


@pytest.mark.parametrize("bad", [
    {"schema": 2, "builds": []},
    {"schema": 1},
    manifest(entry(sha256="xyz")),
    manifest(entry(desktop="xfce")),
    manifest(entry(arch="x86_64")),
    manifest(entry(status="stable")),
    manifest(entry(requires={})),
    manifest(entry(asset="../evil.deb")),
    manifest(entry(sources=[{"asset": "a/b", "sha256": SHA}])),
    manifest(entry(), entry()),
    manifest(entry(asset="native-window-control-gnome_0.1~experimental2_arm64.deb")),
    manifest(entry(sources=[{"asset": "mutter_48.1~rc1.orig.tar.xz", "sha256": SHA}])),
    manifest(entry(), entry(id="ubuntu-25.04-kde-arm64", desktop="kde")),
    manifest(entry(sources=[{"asset": "x.deb", "sha256": SHA}])),
    manifest(entry(), entry(id="ubuntu-25.04-gnome-amd64", arch="amd64", asset="y.deb",
                            sources=[{"asset": "mutter_48.1.orig.tar.xz", "sha256": "b" * 64}])),
])
def test_parse_manifest_rejects_invalid(bad):
    with pytest.raises(cb.ManifestError):
        cb.parse_manifest(bad)


def test_pending_tag_is_accepted_only_for_fragments():
    fragment = [entry(tag="compositor-vPENDING")]
    assert cb.parse_builds(fragment, pending=True)[0].tag == "compositor-vPENDING"
    with pytest.raises(cb.ManifestError):
        cb.parse_builds(fragment)


def test_host_identity_maps_os_release_and_dpkg_arch():
    host = cb.host_identity({"ID": "ubuntu", "VERSION_ID": "25.04"}, "arm64")
    assert host == cb.Host("ubuntu", "25.04", "arm64")


def test_matching_build_requires_every_exact_version():
    builds = cb.parse_manifest(manifest(entry()))
    host = cb.Host("ubuntu", "25.04", "arm64")
    versions = {"gnome-shell": "48.0-1ubuntu1.3", "libmutter-16-0": "48.1-1ubuntu3.1"}
    match = cb.evaluate(builds, host, "gnome", versions.get)
    assert match.build is not None and match.build.id == "ubuntu-25.04-gnome-arm64"
    newer = cb.evaluate(builds, host, "gnome", {**versions, "libmutter-16-0": "48.1-1ubuntu3.2"}.get)
    assert newer.build is None and newer.candidates == builds
    other = cb.evaluate(builds, cb.Host("ubuntu", "25.04", "amd64"), "gnome", versions.get)
    assert other.build is None and other.candidates == ()


def test_repository_manifest_lists_the_qualified_debian_builds():
    builds = cb.load_manifest(ROOT / "integrations/release/compositor-manifest.json")
    qualified = {build.id for build in builds if build.status == "qualified"}
    assert qualified == {"debian-13-gnome-amd64", "debian-13-kde-amd64"}
    digests = {cb.release_asset_name(name): digest for digest, name in
               (line.split() for line in (ROOT / "integrations/release/native-packages.sha256").read_text().splitlines())}
    import re

    served = lambda name: re.sub(r"[^A-Za-z0-9._-]", ".", name)  # noqa: E731 - GitHub's asset renaming
    sources = {served(name): digest for digest, name in
               (line.split() for line in (ROOT / "integrations/release/debian-sources.sha256").read_text().splitlines())}
    for build in builds:
        assert digests.get(build.asset, digests.get(served(build.asset))) == build.sha256
        debian = [item for item in build.sources if item.asset in sources]
        assert debian and all(sources[item.asset] == item.sha256 for item in debian)


def test_builtin_fallback_matches_repository_manifest():
    builds = cb.load_manifest(ROOT / "integrations/release/compositor-manifest.json")
    assert {(b.id, tuple(b.requires)) for b in cb.BUILTIN} == {(b.id, tuple(b.requires)) for b in builds}


def test_find_manifest_prefers_environment(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(manifest(entry())))
    assert cb.find_manifest({cb.ENV_MANIFEST: str(path)}, ()) == path
    assert cb.find_manifest({}, (tmp_path / "missing.json", path)) == path
    assert cb.find_manifest({}, (tmp_path / "missing.json",)) is None


def test_available_builds_falls_back_to_builtin(tmp_path):
    assert cb.available_builds({}, ()) == cb.BUILTIN
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    with pytest.raises(cb.ManifestError):
        cb.available_builds({cb.ENV_MANIFEST: str(broken)}, ())


def test_installed_version_prefers_arch_qualified_query():
    calls = []

    def query(package):
        calls.append(package)
        return {"libmutter-16-0": "1.0"}.get(package)

    assert cb.installed_version("libmutter-16-0", "arm64", query) == "1.0"
    assert calls == ["libmutter-16-0:arm64", "libmutter-16-0"]


def test_release_asset_name_matches_what_github_serves():
    assert cb.release_asset_name("native-window-control-gnome_0.1~experimental2_amd64.deb") == (
        "native-window-control-gnome_0.1.experimental2_amd64.deb")
    assert cb.release_asset_name("mutter_48.7-0+deb13u1.dsc") == "mutter_48.7-0+deb13u1.dsc"


def test_same_asset_may_repeat_across_tags_and_shared_sources_within_a_tag():
    arm = entry()
    amd = entry(id="ubuntu-25.04-gnome-amd64", arch="amd64", asset="y.deb")
    assert len(cb.parse_builds([arm, amd])) == 2
