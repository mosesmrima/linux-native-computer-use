"""doctor's compositor detection on RPM distributions (Fedora), next to the Debian checks."""
from desktop_control import doctor
from desktop_control.doctor import INFO, OK, WARN, Check

FEDORA = {"ID": "fedora", "VERSION_ID": "42"}


def test_rpm_version_parsing(monkeypatch):
    calls = []

    def fake(command, timeout=5):
        calls.append(command)
        return (0, "48.8-1.fc42") if command[-1] == "mutter" else (1, "package kwin is not installed")
    monkeypatch.setattr(doctor, "_run", fake)
    assert doctor.rpm_version("mutter") == "48.8-1.fc42"
    assert doctor.rpm_version("kwin") is None
    assert calls[0][:2] == ["rpm", "-q"]


def test_fedora_compositor_versions():
    versions = {"gnome-shell": "48.8-1.fc42", "mutter": "48.8-1.fc42",
                "native-window-control-gnome": "0.1-0.experimental2.fc42"}
    checks = doctor.check_compositor(versions.get, release=FEDORA)
    assert checks[0].name == "gnome" and checks[0].status == OK
    assert any(c.name == "package:gnome" and c.status == OK for c in checks)
    old = doctor.check_compositor({"gnome-shell": "48.7-1.fc42", "mutter": "48.7-1.fc42"}.get, release=FEDORA)
    assert old[0].status == WARN and "48.8-1.fc42" in old[0].hint
    kde = doctor.check_compositor({"kwin": "6.6.4-2.fc42", "kwin-libs": "6.6.4-2.fc42"}.get, release=FEDORA)
    assert kde[0].name == "kde" and kde[0].status == OK
    assert kde[-1].status == INFO
    newer = doctor.check_compositor({"kwin": "6.6.5-1.fc42"}.get, release=FEDORA)
    assert newer[0].status == WARN


def test_fedora_uses_rpm_and_debian_uses_dpkg(monkeypatch):
    monkeypatch.setattr(doctor, "rpm_version", lambda name: "48.8-1.fc42" if name in ("gnome-shell", "mutter") else None)
    monkeypatch.setattr(doctor, "dpkg_version", lambda name: None)
    assert doctor.check_compositor(release=FEDORA)[0].status == OK
    checks = doctor.check_compositor(release={"ID": "debian", "VERSION_ID": "13"})
    assert checks == [Check("compositor", INFO, "patched compositor not installed",
                            "Optional: only needed for --compositor mode. See the kit README.")]


def test_debian_defaults_unchanged():
    versions = {"gnome-shell": doctor.GNOME_SHELL, "libmutter-16-0": doctor.LIBMUTTER}
    assert doctor.check_compositor(versions.get)[0].status == OK
