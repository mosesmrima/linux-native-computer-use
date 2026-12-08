import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, load_script

sys.path.insert(0, str(ROOT / "integrations/release"))
import compositor_recipes as recipes  # noqa: E402

package = load_script("integrations/package-compositor", "package_compositor")
SOURCES = ROOT / "integrations/release/debian-sources.sha256"


def test_every_recipe_has_its_patch_and_a_unique_package_name():
    loaded = recipes.load_recipes()
    assert {(r.distro, r.release, r.desktop) for r in loaded} == {
        ("debian", "13", "gnome"), ("debian", "13", "kde"), ("ubuntu", "25.04", "gnome"), ("ubuntu", "25.04", "kde")}
    names = [r.deb_name(arch) for r in loaded for arch in ("amd64", "arm64")]
    assert len(names) == len(set(names))
    for recipe in loaded:
        assert (ROOT / recipe.patch).is_file()
        assert recipe.upstream in Path(recipe.patch).name


def test_debian_recipes_match_the_pinned_debian_sources_and_qualified_names():
    pinned = dict(line.split()[::-1] for line in SOURCES.read_text().splitlines())
    for desktop in ("gnome", "kde"):
        recipe = recipes.find_recipe("debian", "13", desktop)
        assert all(pinned[name] == digest for name, digest in recipe.sources)
        assert recipe.deb_name("amd64") == f"native-window-control-{desktop}_0.1~experimental2_amd64.deb"
        assert recipe.asset_name("amd64") == f"native-window-control-{desktop}_0.1.experimental2_amd64.deb"


def test_control_reproduces_the_qualified_debian_depends():
    gnome = package.control_text(recipes.find_recipe("debian", "13", "gnome"), "amd64")
    assert ("Depends: gnome-shell (= 48.7-0+deb13u2), libmutter-16-0 (= 48.7-0+deb13u1), python3, systemd, "
            "python3-gi\n") in gnome
    kde = package.control_text(recipes.find_recipe("debian", "13", "kde"), "amd64")
    assert ("Depends: kwin-wayland (= 4:6.3.6-1+deb13u1), libkwin6 (= 4:6.3.6-1+deb13u1), python3, systemd, "
            "libkf6config-bin\n") in kde


def test_ubuntu_arm64_control_and_service_config():
    recipe = recipes.find_recipe("ubuntu", "25.04", "gnome")
    control = package.control_text(recipe, "arm64")
    assert "Architecture: arm64\n" in control and "Version: 0.1~experimental2+ubuntu25.04\n" in control
    assert "libmutter-16-0 (= 48.1-1ubuntu3.1)" in control and "gnome-shell (= 48.0-1ubuntu1.3)" in control
    config = package.service_config("gnome", "usr/lib/aarch64-linux-gnu/native-window-control", "aarch64-linux-gnu")
    assert "x86_64" not in config and "/usr/lib/aarch64-linux-gnu/mutter-16" in config


def test_recipe_lookup_rejects_unknown_hosts(tmp_path):
    release = tmp_path / "os-release"
    release.write_text('ID=fedora\nVERSION_ID="42"\n')
    with pytest.raises(LookupError):
        recipes.host_recipe("gnome", release)
    release.write_text('ID=ubuntu\nVERSION_ID="25.04"\n')
    assert recipes.host_recipe("kde", release).version == "4:6.3.4-0ubuntu2"


def test_shell_env_is_quoted():
    text = recipes.shell_env(recipes.find_recipe("debian", "13", "kde"))
    assert "RECIPE_VERSION=4:6.3.6-1+deb13u1\n" in text
    assert "RECIPE_SOURCE_FILES='kwin_6.3.6-1+deb13u1.dsc kwin_6.3.6.orig.tar.xz" in text


def write_sources(directory, recipe):
    directory.mkdir()
    for name, _ in recipe.sources:
        (directory / name).write_text(name)
    return recipes.Recipe(**{**recipe.__dict__, "sources": tuple(
        (name, recipes.sha256(directory / name)) for name, _ in recipe.sources)})


def test_verify_sources_requires_exact_set_and_digests(tmp_path):
    recipe = write_sources(tmp_path / "src", recipes.find_recipe("ubuntu", "25.04", "gnome"))
    assert len(recipes.verify_sources(recipe, tmp_path / "src")) == 3
    (tmp_path / "src/extra.patch").write_text("x")
    with pytest.raises(ValueError, match="unexpected"):
        recipes.verify_sources(recipe, tmp_path / "src")
    (tmp_path / "src/extra.patch").unlink()
    (tmp_path / "src/mutter_48.1.orig.tar.xz").write_text("tampered")
    with pytest.raises(ValueError, match="does not match"):
        recipes.verify_sources(recipe, tmp_path / "src")


def test_fragment_and_merge_follow_the_shared_contract(tmp_path):
    recipe = recipes.find_recipe("ubuntu", "25.04", "kde")
    deb = tmp_path / recipe.asset_name("arm64")
    deb.write_bytes(b"deb")
    entry, = recipes.fragment(recipe, "arm64", deb)
    assert entry["asset"] == "native-window-control-kde_0.1.experimental2+ubuntu25.04_arm64.deb"
    assert entry["id"] == "ubuntu-25.04-kde-arm64" and entry["tag"] == "compositor-vPENDING"
    assert entry["status"] == "experimental" and entry["requires"] == {"kwin-wayland": "4:6.3.4-0ubuntu2",
                                                                      "libkwin6": "4:6.3.4-0ubuntu2"}
    with pytest.raises(ValueError):
        recipes.fragment(recipe, "amd64", deb)
    other = recipes.fragment(recipes.find_recipe("debian", "13", "kde"), "arm64",
                             _touch(tmp_path / "native-window-control-kde_0.1.experimental2_arm64.deb"))
    merged = recipes.merge([other, [entry]])
    assert [item["id"] for item in merged] == ["debian-13-kde-arm64", "ubuntu-25.04-kde-arm64"]
    with pytest.raises(ValueError):
        recipes.merge([[entry], [entry]])
    with pytest.raises(ValueError):
        recipes.fragment(recipe, "arm64", _touch(tmp_path / recipe.deb_name("arm64")))


def test_merge_drops_rebuilds_of_builds_already_in_the_manifest(tmp_path):
    rebuild = recipes.fragment(recipes.find_recipe("debian", "13", "gnome"), "amd64",
                               _touch(tmp_path / "native-window-control-gnome_0.1.experimental2_amd64.deb"))
    arm = recipes.fragment(recipes.find_recipe("debian", "13", "gnome"), "arm64",
                           _touch(tmp_path / "native-window-control-gnome_0.1.experimental2_arm64.deb"))
    manifest = ROOT / "integrations/release/compositor-manifest.json"
    merged = recipes.merge([rebuild, arm], manifest=manifest)
    assert [item["id"] for item in merged] == ["debian-13-gnome-arm64"]
    assert recipes.main(["merge", "--manifest", str(manifest), str(_json(tmp_path / "a.json", rebuild)),
                         str(_json(tmp_path / "b.json", arm))]) == 0


def _json(path, data):
    path.write_text(json.dumps(data))
    return path


def _touch(path):
    path.write_bytes(b"x")
    return path


@pytest.mark.skipif(shutil.which("dpkg-deb") is None, reason="needs dpkg-deb")
@pytest.mark.parametrize("desktop", ["gnome", "kde"])
def test_build_produces_an_arm64_package_with_identity(tmp_path, desktop):
    built = tmp_path / "built"
    for relative in ("src/libmutter-16.so.0.0.0", "lib/libkwin.so.6", "plugins/kwin/plugins/windowcontroltrial.so"):
        (built / relative).parent.mkdir(parents=True, exist_ok=True)
        (built / relative).write_bytes(b"\x7fELF")
    typelib = tmp_path / "WindowTrial-1.0.typelib"
    typelib.write_bytes(b"GOBJ")
    copyright_file = tmp_path / "copyright"
    copyright_file.write_text("Format: test\n")
    recipe = recipes.find_recipe("ubuntu", "25.04", desktop)
    deb = package.build(recipe, "arm64", "aarch64-linux-gnu", copyright_file, tmp_path / "out", built, typelib)
    assert deb.name == f"native-window-control-{desktop}_0.1~experimental2+ubuntu25.04_arm64.deb"
    assert subprocess.check_output(["dpkg-deb", "-f", str(deb), "Architecture"], text=True).strip() == "arm64"
    listing = subprocess.check_output(["dpkg-deb", "-c", str(deb)], text=True)
    assert "x86_64" not in listing and f"usr/lib/aarch64-linux-gnu/native-window-control/{desktop}/" in listing
    assert f"usr/share/native-window-control-{desktop}/compositor_builds.py" in listing
    extracted = tmp_path / "x"
    subprocess.run(["dpkg-deb", "-x", str(deb), str(extracted)], check=True)
    doc = extracted / "usr/share/doc" / f"native-window-control-{desktop}"
    assert json.loads((doc / "build.json").read_text())["id"] == f"ubuntu-25.04-{desktop}-arm64"
    assert (doc / Path(recipe.patch).name).is_file()
    assert (doc / "build-source/build-compositor-deb").is_file()
    assert (doc / "build-source/compositor-builds.json").is_file()
    modes = [line.split()[0] for line in listing.splitlines()]
    assert not [mode for mode in modes if mode[5] == "w" or mode[8] == "w"], listing
