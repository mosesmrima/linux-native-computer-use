from desktop_control import doctor
from desktop_control.doctor import FAIL, INFO, OK, WARN, Check


def test_os_release_parsing(tmp_path):
    path = tmp_path / "os-release"
    path.write_text('PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\n# comment\n')
    assert doctor.os_release(path) == {"PRETTY_NAME": "Debian GNU/Linux 13 (trixie)", "ID": "debian",
                                       "VERSION_ID": "13"}
    assert doctor.os_release(tmp_path / "missing") == {}


def test_platform_supported_and_unsupported():
    assert doctor.check_platform({"ID": "debian", "VERSION_ID": "13"}, "x86_64").status == OK
    assert doctor.check_platform({"ID": "ubuntu", "VERSION_ID": "24.04"}, "x86_64").status == WARN
    assert doctor.check_platform({"ID": "debian", "VERSION_ID": "13"}, "aarch64").status == WARN


def test_session_types():
    assert doctor.check_session({}).status == FAIL
    assert doctor.check_session({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}).status == OK
    x11 = doctor.check_session({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"})
    assert x11.status == WARN and "Wayland" in x11.hint


def test_compositor_versions():
    versions = {"gnome-shell": doctor.GNOME_SHELL, "libmutter-16-0": doctor.LIBMUTTER}
    checks = doctor.check_compositor(versions.get)
    assert checks[0].status == OK
    assert checks[-1].status == INFO  # patched package not installed

    versions["native-window-control-gnome"] = "0.1~experimental2"
    checks = doctor.check_compositor(versions.get)
    assert any(check.name == "package:gnome" and check.status == OK for check in checks)

    old = doctor.check_compositor({"gnome-shell": "47.0", "libmutter-16-0": "47.0"}.get)
    assert old[0].status == WARN


def test_kde_detection():
    checks = doctor.check_compositor({"kwin-wayland": "4:6.3.6-1+deb13u1"}.get)
    assert checks[0].name == "kde"


def test_host_missing_and_path_warning(tmp_path):
    missing = doctor.check_host(tmp_path, {"PATH": "/usr/bin"})
    assert missing[0].status == FAIL and "setup" in missing[0].hint

    release = tmp_path / "share/native-linux-computer-use/window-abc"
    release.mkdir(parents=True)
    (release / "codex-window").write_text("#!/bin/sh\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/codex-window").symlink_to(release / "codex-window")
    checks = doctor.check_host(tmp_path, {"PATH": "/usr/bin"})
    assert checks[0].status == OK
    assert any(check.name == "path" and check.status == WARN for check in checks)


def test_codex_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "BUNDLED_CODEX", tmp_path / "absent")
    checks = doctor.check_codex({"PATH": str(tmp_path), "HOME": str(tmp_path)})
    assert checks == [checks[0]] and checks[0].status == WARN


def test_render_summarises():
    text = doctor.render([Check("a", OK, "fine"), Check("b", FAIL, "broken", "fix it"),
                          Check("c", WARN, "meh", "optional")])
    assert "✗ b" in text and "→ fix it" in text and "1 problem(s)" in text and "1 warning(s)" in text
    assert doctor.render([Check("a", OK, "fine")]).endswith("Ready.")


def test_tray_check():
    calls = []

    def run(command, timeout=5):
        calls.append(command)
        return 0, "(true,)"

    present = doctor.check_tray(run)
    assert present.status == OK and "org.kde.StatusNotifierWatcher" in calls[0]
    absent = doctor.check_tray(lambda command, timeout=5: (0, "(false,)"))
    assert absent.status == INFO and "notification" in absent.hint
    broken = doctor.check_tray(lambda command, timeout=5: (1, "no bus"))
    assert broken.status == INFO


def test_crashing_check_is_contained(monkeypatch):
    def broken():
        raise RuntimeError("kaboom")

    for name in ("check_platform", "check_arch", "check_session", "check_python"):
        monkeypatch.setattr(doctor, name, lambda: Check(name, OK, "stub"))
    for name in ("check_introspection", "check_accessibility", "check_portal", "check_tray", "check_codex",
                 "check_host", "check_compositor_build"):
        monkeypatch.setattr(doctor, name, lambda: [])
    monkeypatch.setattr(doctor, "check_compositor", broken)
    checks = doctor.run_checks()
    assert checks[-1].status == FAIL and "kaboom" in checks[-1].detail


def test_main_json_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "run_checks", lambda prefix=None: [Check("x", FAIL, "bad")])
    assert doctor.main(["--json"]) == 1
    assert '"status": "fail"' in capsys.readouterr().out


def test_arch_reported_for_agent_commands():
    amd = doctor.check_arch("x86_64")
    assert amd.status == OK and "x86_64" in amd.detail and "bundled" in amd.detail
    arm = doctor.check_arch("aarch64")
    assert arm.status == OK and "aarch64" in arm.detail and "download" in arm.detail
    other = doctor.check_arch("riscv64")
    assert other.status == FAIL and "riscv64" in other.detail


def test_compositor_build_availability(root):
    from desktop_control import compositor_assets as ca

    manifest = root / "integrations/release/compositor-manifest.json"
    found = doctor.check_compositor_build(manifest, ca.Host("debian", "13", "amd64"))
    assert found.status == OK and "debian-13-gnome-amd64" in found.detail
    missing = doctor.check_compositor_build(manifest, ca.Host("debian", "13", "arm64"))
    assert missing.status == INFO and "arm64" in missing.detail
    broken = doctor.check_compositor_build(root / "nope.json", ca.Host("debian", "13", "amd64"))
    assert broken.status == WARN
