import json

import pytest
from conftest import ROOT, load_script

from desktop_control import compositor_builds as cb

helper = load_script("integrations/window-control-session", "window_control_session")
UBUNTU_ARM = cb.Host("ubuntu", "25.04", "arm64")
UBUNTU_GNOME = {"gnome-shell": "48.0-1ubuntu1.3", "libmutter-16-0": "48.1-1ubuntu3.1"}


def install_identity(prefix, desktop="gnome", requires=None):
    doc = prefix / "share/doc" / f"native-window-control-{desktop}"
    doc.mkdir(parents=True)
    (doc / "build.json").write_text(json.dumps({
        "schema": 1, "id": f"ubuntu-25.04-{desktop}-arm64", "desktop": desktop, "distro": "ubuntu",
        "release": "25.04", "arch": "arm64", "requires": requires or UBUNTU_GNOME}))


def test_installed_identity_matches_exact_versions(tmp_path):
    install_identity(tmp_path)
    build = helper.compatible_build("gnome", tmp_path, cb, UBUNTU_GNOME.get, UBUNTU_ARM)
    assert build.id == "ubuntu-25.04-gnome-arm64"


def test_installed_identity_rejects_upgraded_library(tmp_path):
    install_identity(tmp_path)
    upgraded = {**UBUNTU_GNOME, "libmutter-16-0": "48.1-1ubuntu3.2"}
    with pytest.raises(RuntimeError, match="libmutter-16-0 48.1-1ubuntu3.1"):
        helper.compatible_build("gnome", tmp_path, cb, upgraded.get, UBUNTU_ARM)


def test_identity_for_another_host_is_refused(tmp_path):
    install_identity(tmp_path)
    with pytest.raises(RuntimeError, match="No gnome compositor build exists for debian 13 amd64"):
        helper.compatible_build("gnome", tmp_path, cb, UBUNTU_GNOME.get, cb.Host("debian", "13", "amd64"))


def test_checkout_falls_back_to_the_repository_manifest(tmp_path, monkeypatch):
    monkeypatch.delenv(cb.ENV_MANIFEST, raising=False)
    versions = {"kwin-wayland": "4:6.3.6-1+deb13u1", "libkwin6": "4:6.3.6-1+deb13u1"}
    build = helper.compatible_build("kde", tmp_path, cb, versions.get, cb.Host("debian", "13", "amd64"))
    assert build.id == "debian-13-kde-amd64" and build.status == "qualified"


def test_enable_checks_the_build_before_touching_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def refuse(desktop, prefix):
        raise RuntimeError("mismatch")

    with pytest.raises(RuntimeError, match="mismatch"):
        helper.run("kde", "enable", prefix=tmp_path, reload_manager=lambda: None, check_build=refuse)
    assert not (tmp_path / "config").exists() and not (tmp_path / "state").exists()


def test_build_status_reports_errors_without_raising(tmp_path):
    def refuse(desktop, prefix):
        raise RuntimeError("mismatch")

    assert helper.build_status("gnome", tmp_path, refuse) == {"compositor_build": None,
                                                             "compositor_build_error": "mismatch"}


def test_helper_loads_the_packaged_module_first(tmp_path):
    shipped = tmp_path / "share/native-window-control-kde"
    shipped.mkdir(parents=True)
    (shipped / "compositor_builds.py").write_text((ROOT / "desktop_control/compositor_builds.py").read_text()
                                                 + "\nPACKAGED = True\n")
    assert helper.load_builds_module("kde", tmp_path).PACKAGED is True
