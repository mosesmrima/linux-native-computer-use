"""The per-user session helper must find the package's drop-in on Debian (.deb docs) and Fedora (RPM)."""
import pytest

from conftest import load_script

helper = load_script("integrations/window-control-session", "window_control_session")


def write(path, text="[Service]\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.mark.parametrize("desktop", ["gnome", "kde"])
def test_debian_package_configuration_in_docs(tmp_path, desktop):
    debian = write(tmp_path / f"share/doc/native-window-control-{desktop}/window-control.conf")
    assert helper.package_configuration(tmp_path, desktop) == debian


@pytest.mark.parametrize("desktop", ["gnome", "kde"])
def test_rpm_package_configuration_outside_docs(tmp_path, desktop):
    # RPM installs may skip %doc files (tsflags=nodocs), so the RPM keeps the drop-in in share/.
    rpm = write(tmp_path / f"share/native-window-control/{desktop}/window-control.conf")
    assert helper.package_configuration(tmp_path, desktop) == rpm


def test_debian_location_wins_when_both_exist(tmp_path):
    debian = write(tmp_path / "share/doc/native-window-control-gnome/window-control.conf")
    write(tmp_path / "share/native-window-control/gnome/window-control.conf")
    assert helper.package_configuration(tmp_path, "gnome") == debian


def test_missing_configuration_points_at_debian_path(tmp_path):
    path = helper.package_configuration(tmp_path, "kde")
    assert not path.exists() and path == tmp_path / "share/doc/native-window-control-kde/window-control.conf"


def test_status_reports_rpm_configuration(tmp_path, monkeypatch, capsys):
    import json
    write(tmp_path / "prefix/share/native-window-control/kde/window-control.conf")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(helper, "KdeSettings", lambda config: type("S", (), {"configured": lambda self: False})())
    helper.run("kde", "status", prefix=tmp_path / "prefix", reload_manager=lambda: None)
    assert json.loads(capsys.readouterr().out)["package_configuration_present"] is True
