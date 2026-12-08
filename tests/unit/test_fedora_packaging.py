"""Pure logic of the Fedora 42 compositor packaging (packaging/fedora)."""
import hashlib
import io
import json
import re
import sys
import tarfile

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "packaging/fedora"))
import fedora_compositor as fc  # noqa: E402

PINS = ROOT / "packaging/fedora/fedora-42.json"


@pytest.fixture
def pins():
    return fc.load_pins(PINS, ROOT)


def test_pins_reference_existing_patches_and_exact_versions(pins):
    assert pins.release == "42" and pins.dist == ".fc42"
    assert set(pins.desktops) == {"gnome", "kde"}
    for desktop in pins.desktops.values():
        assert re.fullmatch(r"[0-9a-f]{64}", desktop.sha256)
        assert desktop.srpm.endswith(".fc42.src.rpm")
        for patch in desktop.patches:
            assert (ROOT / patch).is_file()
        assert all(version.endswith(".fc42") for version in desktop.requires.values())
    assert pins.desktops["gnome"].requires == {"gnome-shell": "48.8-1.fc42", "mutter": "48.8-1.fc42"}
    assert pins.desktops["kde"].plugin_patch and (ROOT / pins.desktops["kde"].plugin_patch).is_file()


def test_pins_never_point_at_the_pinned_debian_kwin_patch(pins):
    assert "native/kwin-window-control/kwin-6.3.6.patch" not in pins.desktops["kde"].patches


def test_load_pins_rejects_plain_http_and_missing_files(tmp_path):
    data = json.loads(PINS.read_text())
    data["srpm_base"] = "http://example.org/packages"
    bad = tmp_path / "pins.json"
    bad.write_text(json.dumps(data))
    with pytest.raises(fc.PackagingError, match="HTTPS"):
        fc.load_pins(bad, ROOT)
    data = json.loads(PINS.read_text())
    data["desktops"]["gnome"]["patches"] = ["native/missing.patch"]
    bad.write_text(json.dumps(data))
    with pytest.raises(fc.PackagingError, match="missing.patch"):
        fc.load_pins(bad, ROOT)


def test_srpm_url_uses_the_first_letter_directory(pins):
    assert fc.srpm_url(pins, pins.desktops["kde"].srpm) == (
        "https://archives.fedoraproject.org/pub/archive/fedora/linux/updates/42/Everything/source/tree/"
        "Packages/k/kwin-6.6.4-2.fc42.src.rpm")
    with pytest.raises(fc.PackagingError):
        fc.srpm_url(pins, "../evil.src.rpm")


def test_arch_names_follow_debian_naming():
    assert fc.debian_arch("x86_64") == "amd64"
    assert fc.debian_arch("aarch64") == "arm64"
    with pytest.raises(fc.PackagingError):
        fc.debian_arch("ppc64le")


def test_rpm_file_name_has_no_tilde(pins):
    name = fc.rpm_filename(pins, "gnome", "aarch64")
    assert name == "native-window-control-gnome-0.1-0.experimental2.fc42.aarch64.rpm"
    assert "~" not in name


def test_inject_patches_after_last_source_or_patch_line():
    spec = "Name: x\nSource0: a.tar.xz\nSource1: b\nPatch: fedora.patch\n\n%prep\n%autosetup -p1\n"
    result = fc.inject_patches(spec, ["one.patch", "two.patch"])
    lines = result.splitlines()
    index = lines.index("Patch: fedora.patch")
    assert lines[index + 1:index + 3] == ["Patch9001: one.patch", "Patch9002: two.patch"]
    assert spec != result and "Patch9001" not in spec  # input left untouched


def test_inject_patches_requires_autosetup():
    with pytest.raises(fc.PackagingError, match="autosetup"):
        fc.inject_patches("Source0: a\n%prep\n%setup -q\n", ["one.patch"])


def test_session_config_uses_lib64_and_private_kwin_binary():
    gnome = fc.session_config("gnome")
    assert "Environment=LD_LIBRARY_PATH=/usr/lib64/native-window-control/gnome\n" in gnome
    assert "GI_TYPELIB_PATH=/usr/lib64/native-window-control/gnome/typelib:/usr/lib64/mutter-16" in gnome
    assert "PATH=" not in gnome.replace("LD_LIBRARY_PATH=", "").replace("TYPELIB_PATH=", "")
    kde = fc.session_config("kde")
    assert "Environment=QT_PLUGIN_PATH=/usr/lib64/native-window-control/kde/plugins\n" in kde
    # The stock kwin_wayland has file capabilities, so the loader would ignore LD_LIBRARY_PATH.
    assert "Environment=PATH=/usr/lib64/native-window-control/kde/bin:/usr/local/bin:/usr/bin\n" in kde
    assert kde.startswith("[Service]\nEnvironment=NATIVE_WINDOW_CONTROL=1\n")


def test_rpm_requires_are_exact_and_arch_bound(pins):
    requires = fc.rpm_requires(pins, "kde")
    assert "kwin%{?_isa} = 6.6.4-2.fc42" in requires
    assert "kwin-libs%{?_isa} = 6.6.4-2.fc42" in requires
    assert "/usr/bin/kreadconfig6" in requires and "python3" in requires
    assert "python3-gobject" in fc.rpm_requires(pins, "gnome")


def test_manifest_fragment_matches_shared_contract(pins):
    sources = [{"asset": "mutter-48.8-1.fc42.src.rpm", "sha256": "a" * 64}]
    fragment = fc.manifest_fragment(pins, "gnome", "x86_64", "pkg.rpm", "b" * 64, sources)
    assert fragment == [{
        "id": "fedora-42-gnome-amd64", "desktop": "gnome", "distro": "fedora", "release": "42",
        "arch": "amd64", "format": "rpm", "tag": "compositor-vPENDING", "asset": "pkg.rpm",
        "sha256": "b" * 64, "requires": {"gnome-shell": "48.8-1.fc42", "mutter": "48.8-1.fc42"},
        "sources": sources, "status": "experimental"}]
    with pytest.raises(fc.PackagingError):
        fc.manifest_fragment(pins, "gnome", "x86_64", "pkg.rpm", "not-a-digest", sources)


def test_verify_sha256(tmp_path):
    path = tmp_path / "file"
    path.write_bytes(b"data")
    digest = hashlib.sha256(b"data").hexdigest()
    assert fc.verify_sha256(path, digest) == digest
    with pytest.raises(fc.PackagingError, match="sha256"):
        fc.verify_sha256(path, "0" * 64)


def test_source_tarball_is_deterministic(tmp_path):
    first, second = tmp_path / "a.tar.gz", tmp_path / "b.tar.gz"
    paths = ["packaging/fedora", "native/kwin-window-control-6.6.4", "integrations/window-control-session"]
    fc.write_source_tarball(ROOT, paths, first, "native-window-control-kde-0.1")
    fc.write_source_tarball(ROOT, paths, second, "native-window-control-kde-0.1")
    assert first.read_bytes() == second.read_bytes()
    with tarfile.open(fileobj=io.BytesIO(first.read_bytes())) as archive:
        names = archive.getnames()
        assert "native-window-control-kde-0.1/packaging/fedora/fedora-42.json" in names
        assert all(member.mtime == 0 and member.uid == 0 for member in archive.getmembers())
    assert names == sorted(names)


def test_source_tarball_rejects_paths_outside_root(tmp_path):
    with pytest.raises(fc.PackagingError):
        fc.write_source_tarball(ROOT, ["../etc"], tmp_path / "x.tar.gz", "x")


def test_spec_template_takes_requires_and_hides_private_provides():
    spec = (ROOT / "packaging/fedora/native-window-control.spec").read_text()
    assert "Requires:       %{nwc_requires}" in spec
    assert "__provides_exclude_from" in spec
    assert "ExclusiveArch:  x86_64 aarch64" in spec


def test_workflow_matrix_and_permissions():
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github/workflows/compositor-fedora.yml").read_text()
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    build = workflow["jobs"]["build"]
    include = build["strategy"]["matrix"]["include"]
    assert {(item["arch"], item["runner"]) for item in include} == {
        ("x86_64", "ubuntu-24.04"), ("aarch64", "ubuntu-24.04-arm")}
    assert build["strategy"]["matrix"]["desktop"] == ["gnome", "kde"]
    for line in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", line), line
    assert "persist-credentials: false" in text
    assert re.search(r"fedora:42@sha256:[0-9a-f]{64}", text)


def test_relocate_cmake_points_absolute_paths_at_the_build_root():
    text = ('INTERFACE_INCLUDE_DIRECTORIES "/usr/include/kwin;/usr/include/kwin/x;/usr/include/KF6"\n'
            'IMPORTED_LOCATION_RELWITHDEBINFO "/usr/lib64/libkwin.so.6.6.4"\n')
    result = fc.relocate_cmake(text, "/var/tmp/b")
    assert '"/var/tmp/b/usr/include/kwin;/var/tmp/b/usr/include/kwin/x;/usr/include/KF6"' in result
    assert '"/var/tmp/b/usr/lib64/libkwin.so.6.6.4"' in result
    assert fc.relocate_cmake(result, "/var/tmp/b") == result
