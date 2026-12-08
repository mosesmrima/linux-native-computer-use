import json
import os
from pathlib import Path

import pytest

from desktop_control import grant_store as gs
from desktop_control.window_session import SessionError

NOW = 1_800_000_000.0
DAY = 86400


@pytest.fixture
def env(tmp_path):
    return {"XDG_CONFIG_HOME": str(tmp_path / "config"), "HOME": str(tmp_path)}


def calc(**changes):
    values = {"exe": "/usr/bin/gnome-calculator", "script": None, "app_id": "org.gnome.Calculator"}
    return gs.AppIdentity(**{**values, **changes})


def fake_proc(tmp_path, pid, exe, cmdline=(), environ=None):
    directory = tmp_path / "proc" / str(pid)
    directory.mkdir(parents=True)
    (directory / "exe").symlink_to(exe)
    (directory / "cmdline").write_bytes(b"\0".join(arg.encode() for arg in cmdline) + b"\0")
    (directory / "environ").write_bytes(b"\0".join(f"{k}={v}".encode() for k, v in (environ or {}).items()))
    return tmp_path / "proc"


def test_store_path_follows_xdg(env, tmp_path):
    assert gs.store_path(env) == tmp_path / "config/native-linux-computer-use/grants.json"
    assert gs.store_path({"HOME": str(tmp_path)}) == tmp_path / ".config/native-linux-computer-use/grants.json"


def test_remember_writes_private_atomic_file(env):
    record = gs.remember(calc(), "Calculator", env=env, now=NOW)
    path = gs.store_path(env)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    assert record.app == "org.gnome.Calculator"
    assert record.expires_at == NOW + 30 * DAY
    assert record.restore_token is None
    assert [p.name for p in path.parent.iterdir()] == ["grants.json"]  # no leftover temp files
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["grants"][0]["exe"] == "/usr/bin/gnome-calculator"


def test_remember_replaces_same_app_and_keeps_others(env):
    gs.remember(calc(), "Calculator", env=env, now=NOW)
    gs.remember(calc(exe="/usr/bin/gedit", app_id=None), "Text Editor", env=env, now=NOW)
    gs.remember(calc(), "Calculator", env=env, now=NOW + 10)
    records = gs.load(env=env, now=NOW + 20)
    assert sorted(r.app for r in records) == ["gedit", "org.gnome.Calculator"]
    assert next(r for r in records if r.app == "org.gnome.Calculator").granted_at == NOW + 10


def test_records_expire(env):
    gs.remember(calc(), "Calculator", env=env, now=NOW)
    assert gs.load(env=env, now=NOW + 30 * DAY - 1)
    assert gs.load(env=env, now=NOW + 30 * DAY + 1) == ()


def test_expiry_days_come_from_human_settings(env):
    path = gs.store_path(env)
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_text(json.dumps({"version": 1, "settings": {"remember_days": 7}, "grants": []}))
    path.chmod(0o600)
    assert gs.remember_days(env) == 7
    record = gs.remember(calc(), "Calculator", env=env, now=NOW)
    assert record.expires_at == NOW + 7 * DAY
    assert json.loads(path.read_text())["settings"] == {"remember_days": 7}


@pytest.mark.parametrize("days", [0, -1, 10_000, "30", True])
def test_bad_expiry_setting_is_rejected(env, days):
    path = gs.store_path(env)
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_text(json.dumps({"version": 1, "settings": {"remember_days": days}, "grants": []}))
    path.chmod(0o600)
    with pytest.raises(SessionError, match="remember_days"):
        gs.remember_days(env)


def test_find_matches_app_id_key_or_executable(env):
    gs.remember(calc(), "Calculator", env=env, now=NOW)
    for query in ("org.gnome.Calculator", "gnome-calculator", "/usr/bin/gnome-calculator"):
        assert len(gs.find(query, env=env, now=NOW)) == 1, query
    assert gs.find("Calculator", env=env, now=NOW) == ()  # the display name is app-controlled


def test_revoke_removes_records(env):
    gs.remember(calc(), "Calculator", env=env, now=NOW)
    assert gs.revoke("gnome-calculator", env=env, now=NOW) == ("org.gnome.Calculator",)
    assert gs.load(env=env, now=NOW) == ()
    with pytest.raises(SessionError, match="No remembered app"):
        gs.revoke("gnome-calculator", env=env, now=NOW)


def test_record_matches_identity_not_names():
    record = gs.GrantRecord(app="org.gnome.Calculator", exe="/usr/bin/gnome-calculator", script=None,
                            app_id="org.gnome.Calculator", name="Calculator", granted_at=NOW, expires_at=NOW + DAY)
    assert record.matches(calc())
    assert record.matches(calc(app_id=None))  # the launcher environment is only a label
    assert not record.matches(calc(exe="/home/user/gnome-calculator"))


def test_public_view_hides_restore_token():
    record = gs.GrantRecord(app="a", exe="/usr/bin/a", script=None, app_id=None, name="A", granted_at=NOW,
                            expires_at=NOW + DAY, restore_token="secret")
    view = record.public()
    assert "restore_token" not in view and view["expires_at"].endswith("Z")


def test_refuses_symlinked_directory(env, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    Path(env["XDG_CONFIG_HOME"]).mkdir()
    (Path(env["XDG_CONFIG_HOME"]) / "native-linux-computer-use").symlink_to(target)
    with pytest.raises(SessionError, match="Refusing"):
        gs.load(env=env, now=NOW)


def test_refuses_symlinked_file(env, tmp_path):
    path = gs.store_path(env)
    path.parent.mkdir(parents=True, mode=0o700)
    (tmp_path / "forged.json").write_text('{"version": 1, "grants": []}')
    path.symlink_to(tmp_path / "forged.json")
    with pytest.raises(SessionError, match="Refusing"):
        gs.load(env=env, now=NOW)
    with pytest.raises(SessionError, match="Refusing"):
        gs.remember(calc(), "Calculator", env=env, now=NOW)


def test_refuses_file_writable_by_others(env):
    gs.remember(calc(), "Calculator", env=env, now=NOW)
    gs.store_path(env).chmod(0o666)
    with pytest.raises(SessionError, match="Refusing"):
        gs.load(env=env, now=NOW)


@pytest.mark.parametrize("content", ["not json", "[]", '{"version": 2, "grants": []}',
                                     '{"version": 1, "grants": [{"app": 1}]}'])
def test_corrupt_store_is_an_explicit_error(env, content):
    path = gs.store_path(env)
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_text(content)
    path.chmod(0o600)
    with pytest.raises(SessionError, match="grants.json"):
        gs.load(env=env, now=NOW)


def test_missing_store_is_empty(env):
    assert gs.load(env=env, now=NOW) == ()
    assert gs.remember_days(env) == gs.DEFAULT_REMEMBER_DAYS


def test_identity_for_native_binary(tmp_path):
    proc = fake_proc(tmp_path, 42, "/usr/bin/gnome-calculator", ["gnome-calculator"],
                     {"GIO_LAUNCHED_DESKTOP_FILE": "/usr/share/applications/org.gnome.Calculator.desktop",
                      "GIO_LAUNCHED_DESKTOP_FILE_PID": "42"})
    identity = gs.identity_for_pid(42, proc=proc)
    assert identity == calc()
    assert identity.key == "org.gnome.Calculator"


def test_desktop_id_inherited_from_a_parent_is_ignored(tmp_path):
    # A terminal launched from a desktop file passes its own id to everything started inside it.
    proc = fake_proc(tmp_path, 42, "/usr/bin/gedit", ["gedit"],
                     {"GIO_LAUNCHED_DESKTOP_FILE": "/usr/share/applications/org.gnome.Terminal.desktop",
                      "GIO_LAUNCHED_DESKTOP_FILE_PID": "7"})
    assert gs.identity_for_pid(42, proc=proc).key == "gedit"


def test_two_apps_with_one_key_keep_separate_records(env):
    gs.remember(calc(app_id="shared"), "One", env=env, now=NOW)
    gs.remember(calc(exe="/usr/bin/other", app_id="shared"), "Two", env=env, now=NOW)
    assert len(gs.find("shared", env=env, now=NOW)) == 2


def test_identity_ignores_malformed_desktop_id(tmp_path):
    proc = fake_proc(tmp_path, 42, "/usr/bin/gedit", ["gedit"], {"GIO_LAUNCHED_DESKTOP_FILE": "/x/../bad id;.desktop",
                                                         "GIO_LAUNCHED_DESKTOP_FILE_PID": "42"})
    identity = gs.identity_for_pid(42, proc=proc)
    assert identity.app_id is None and identity.key == "gedit"


def test_identity_for_interpreted_app_includes_script(tmp_path):
    script = tmp_path / "tool.py"
    script.write_text("")
    proc = fake_proc(tmp_path, 7, "/usr/bin/python3.13", ["python3", "-u", str(script), "--flag"])
    identity = gs.identity_for_pid(7, proc=proc)
    assert identity.script == str(script) and identity.key == "tool.py"


def test_relative_script_resolves_against_the_apps_directory(tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    (workdir / "tool.py").write_text("")
    proc = fake_proc(tmp_path, 8, "/usr/bin/python3", ["python3", "tool.py"])
    (proc / "8" / "cwd").symlink_to(workdir)
    assert gs.identity_for_pid(8, proc=proc).script == str(workdir / "tool.py")


def test_interpreter_without_script_cannot_be_remembered(tmp_path):
    proc = fake_proc(tmp_path, 7, "/usr/bin/python3", ["python3", "-c", "print(1)"])
    with pytest.raises(SessionError, match="interpreter"):
        gs.identity_for_pid(7, proc=proc)


def test_deleted_executable_cannot_be_remembered(tmp_path):
    proc = fake_proc(tmp_path, 9, "/usr/bin/app (deleted)", ["app"])
    with pytest.raises(SessionError, match="replaced"):
        gs.identity_for_pid(9, proc=proc)


def test_identity_of_exited_process(tmp_path):
    with pytest.raises(SessionError, match="process"):
        gs.identity_for_pid(1234, proc=tmp_path)


def test_live_process_identity_reads_proc():
    try:
        identity = gs.identity_for_pid(os.getpid())
    except SessionError as error:  # "python3 -m pytest" has no script file to bind to
        assert "interpreter" in str(error)
    else:
        assert Path(identity.exe).name.startswith("python")


def test_gjs_apps_bind_to_their_module_file(tmp_path):
    # /usr/bin/gjs resolves to gjs-console; without the script every GJS app would share one identity.
    module = tmp_path / "org.gnome.Weather"
    module.write_text("// app")
    proc = fake_proc(tmp_path, 5, "/usr/bin/gjs-console", ["/usr/bin/gjs", "-m", str(module)])
    assert gs.identity_for_pid(5, proc=proc).script == str(module)


def test_python_module_flag_still_refuses(tmp_path):
    module = tmp_path / "pkg.py"
    module.write_text("")
    proc = fake_proc(tmp_path, 5, "/usr/bin/python3.13", ["python3", "-m", str(module)])
    with pytest.raises(SessionError, match="interpreter"):
        gs.identity_for_pid(5, proc=proc)


@pytest.mark.parametrize("exe", ["/usr/lib/electron/electron", "/usr/lib/electron33/electron33",
                                 "/usr/bin/mono-sgen", "/usr/lib/dotnet/dotnet", "/usr/bin/fish"])
def test_shared_runtimes_need_an_app_file(tmp_path, exe):
    proc = fake_proc(tmp_path, 6, exe, [exe, "--no-sandbox"])
    with pytest.raises(SessionError, match="interpreter"):
        gs.identity_for_pid(6, proc=proc)
    bundle = tmp_path / "app.asar"
    bundle.write_text("")
    proc = fake_proc(tmp_path / "b", 6, exe, [exe, str(bundle)])
    assert gs.identity_for_pid(6, proc=proc).script == str(bundle)


def test_relative_xdg_config_home_is_ignored(tmp_path):
    # The XDG spec says relative values are invalid; they would resolve against the daemon's cwd.
    expected = tmp_path / ".config/native-linux-computer-use/grants.json"
    assert gs.store_path({"XDG_CONFIG_HOME": "rel", "HOME": str(tmp_path)}) == expected


def test_held_lock_times_out_instead_of_hanging(env, monkeypatch):
    import fcntl

    gs.remember(calc(), "Calculator", env=env, now=NOW)
    monkeypatch.setattr(gs, "LOCK_SECONDS", 0.2)
    holder = os.open(gs.store_path(env).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX)
        with pytest.raises(SessionError, match="busy"):
            gs.remember(calc(), "Calculator", env=env, now=NOW)
    finally:
        os.close(holder)
