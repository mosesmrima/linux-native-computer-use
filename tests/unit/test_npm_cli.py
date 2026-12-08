import json

import pytest

from conftest import load_script


@pytest.fixture
def cli():
    return load_script("integrations/npm/bin/linux-native-computer-use", "npm_cli")


def test_version_matches_python_package(cli, root):
    from desktop_control import __version__

    manifest = json.loads((root / "integrations/npm/package.json").read_text())
    assert manifest["version"] == __version__


def test_help_lists_commands_and_examples(cli):
    text = cli.build_parser().format_help()
    for command in ("setup", "doctor", "skills", "uninstall", "verify", "preview"):
        assert command in text
    assert "linux-window select" in text


def test_skills_install_list_uninstall(cli, tmp_path, capsys, root, monkeypatch):
    monkeypatch.setattr(cli, "SKILL_SOURCE", root / "skills/linux-window")
    cli.skills("install", "all", tmp_path)
    for relative in (".agents/skills/linux-window", ".claude/skills/linux-window"):
        assert (tmp_path / relative / "SKILL.md").is_file()
    cli.skills("list", "all", tmp_path)
    assert capsys.readouterr().out.count(": installed") == 2
    cli.skills("install", "claude", tmp_path)  # reinstall updates in place
    cli.skills("uninstall", "all", tmp_path)
    assert not (tmp_path / ".agents/skills/linux-window").exists()


def test_skills_refuse_foreign_directory(cli, tmp_path):
    foreign = tmp_path / ".claude/skills/linux-window"
    foreign.mkdir(parents=True)
    (foreign / "SKILL.md").write_text("---\nname: linux-window\n---\nmy own customised copy\n")
    with pytest.raises(SystemExit):
        cli.skills("install", "claude", tmp_path)
    assert "customised" in (foreign / "SKILL.md").read_text()


def test_uninstall_removes_only_owned_files(cli, tmp_path, capsys):
    release = tmp_path / cli.INSTALL_DIR / "window-1"
    release.mkdir(parents=True)
    (release / "codex-window").write_text("")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/codex-window").symlink_to(release / "codex-window")
    (tmp_path / "bin/linux-window").symlink_to(release / "codex-window")
    cli.uninstall(tmp_path)
    assert not (tmp_path / "bin/linux-window").exists()
    assert not (tmp_path / "bin/codex-window").exists()
    assert not (tmp_path / cli.INSTALL_DIR).exists()
    assert "Removed" in capsys.readouterr().out


def test_uninstall_refuses_foreign_command(cli, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/codex-window").write_text("someone else's")
    with pytest.raises(SystemExit):
        cli.uninstall(tmp_path)
    assert (tmp_path / "bin/codex-window").exists()


def test_uninstall_nothing(cli, tmp_path, capsys):
    cli.uninstall(tmp_path)
    assert "Nothing to remove" in capsys.readouterr().out


def test_uninstall_refuses_dangling_foreign_symlink(cli, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/codex-window").symlink_to(tmp_path / "elsewhere/codex-window")
    (tmp_path / cli.INSTALL_DIR).mkdir(parents=True)
    with pytest.raises(SystemExit):
        cli.uninstall(tmp_path)
    assert (tmp_path / cli.INSTALL_DIR).exists()


def test_codex_rule_install_and_uninstall(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cli.codex_rule("install")
    rule = tmp_path / "rules/linux-window.rules"
    text = rule.read_text()
    assert cli.CODEX_RULE_MARKER in text and 'decision = "allow"' in text and '"linux-window"' in text
    cli.codex_rule("uninstall")
    assert not rule.exists()


def test_codex_rule_refuses_foreign_file(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules/linux-window.rules").write_text("prefix_rule(pattern=['x'])\n")
    with pytest.raises(SystemExit):
        cli.codex_rule("install")


def test_uninstall_refuses_unknown_files_in_install_root(cli, tmp_path):
    root = tmp_path / cli.INSTALL_DIR
    root.mkdir(parents=True)
    (root / "important-notes.txt").write_text("keep me")
    with pytest.raises(SystemExit):
        cli.uninstall(tmp_path)
    assert (root / "important-notes.txt").exists()


def test_codex_rule_allows_only_window_subcommands(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cli.codex_rule("install")
    text = (tmp_path / "rules/linux-window.rules").read_text()
    assert ('["select", "observe", "press", "set-text", "click", "toggle", "check", "uncheck", "select-option", '
            '"expand", "collapse", "scroll", "set-value", "clear", "key", "wait", "screenshot", "status", "release", "sessions", "grants", "apps", "open"]') in text
    assert '"launch"' not in text.split("not_match")[0]


def test_codex_rule_covers_every_window_command(cli):
    from desktop_control.window_cli import COMMANDS

    assert set(cli.WINDOW_SUBCOMMANDS) == set(COMMANDS)


# -- skills install --claude-permission ------------------------------------------------------------

@pytest.fixture
def claude_home(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return home


def _settings(home):
    return json.loads((home / "settings.json").read_text())


def test_claude_permission_creates_settings_when_missing(cli, claude_home, capsys):
    cli.claude_permission("install")
    assert _settings(claude_home) == {"permissions": {"allow": [cli.CLAUDE_PERMISSION]}}
    assert cli.CLAUDE_PERMISSION == "Bash(linux-window:*)"
    assert (claude_home / cli.CLAUDE_PERMISSION_MARKER).is_file()
    assert "Bash(linux-window:*)" in capsys.readouterr().out


def test_claude_permission_preserves_other_settings_and_order(cli, claude_home):
    claude_home.mkdir()
    original = {"model": "opus", "env": {"A": "ü"},
                "permissions": {"deny": ["Bash(rm:*)"], "allow": ["Read"], "defaultMode": "plan"}, "hooks": {}}
    (claude_home / "settings.json").write_text(json.dumps(original, indent=2))
    (claude_home / "settings.json").chmod(0o600)
    cli.claude_permission("install")
    updated = _settings(claude_home)
    assert updated["permissions"]["allow"] == ["Read", cli.CLAUDE_PERMISSION]
    rest = {k: v for k, v in original.items() if k != "permissions"}
    assert {k: v for k, v in updated.items() if k != "permissions"} == rest
    assert list(updated) == list(original) and list(updated["permissions"]) == ["deny", "allow", "defaultMode"]
    assert updated["permissions"]["deny"] == ["Bash(rm:*)"]
    assert (claude_home / "settings.json").stat().st_mode & 0o777 == 0o600
    assert "ü" in (claude_home / "settings.json").read_text()  # not re-escaped
    assert sorted(p.name for p in claude_home.iterdir()) == sorted([cli.CLAUDE_PERMISSION_MARKER, "settings.json"])


def test_claude_permission_is_idempotent(cli, claude_home):
    cli.claude_permission("install")
    first = (claude_home / "settings.json").read_text()
    cli.claude_permission("install")
    assert (claude_home / "settings.json").read_text() == first
    assert _settings(claude_home)["permissions"]["allow"].count(cli.CLAUDE_PERMISSION) == 1


def test_claude_permission_uninstall_removes_only_its_entry(cli, claude_home):
    claude_home.mkdir()
    (claude_home / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Read"]}, "x": 1}))
    cli.claude_permission("install")
    cli.claude_permission("uninstall")
    assert _settings(claude_home) == {"permissions": {"allow": ["Read"]}, "x": 1}
    assert not (claude_home / cli.CLAUDE_PERMISSION_MARKER).exists()


def test_claude_permission_uninstall_keeps_entry_the_user_added(cli, claude_home):
    claude_home.mkdir()
    mine = {"permissions": {"allow": ["Bash(linux-window:*)"]}}
    (claude_home / "settings.json").write_text(json.dumps(mine))
    cli.claude_permission("install")  # already there and not ours, so no marker
    assert not (claude_home / cli.CLAUDE_PERMISSION_MARKER).exists()
    cli.claude_permission("uninstall")
    assert _settings(claude_home) == mine


def test_claude_permission_uninstall_without_settings_is_noop(cli, claude_home):
    cli.claude_permission("uninstall")
    assert not (claude_home / "settings.json").exists()


def test_claude_permission_list(cli, claude_home, capsys):
    cli.claude_permission("list")
    assert "not allowed" in capsys.readouterr().out
    cli.claude_permission("install")
    capsys.readouterr()
    cli.claude_permission("list")
    assert ": allowed" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["{not json", "[]", '{"permissions": []}', '{"permissions": {"allow": "x"}}'])
def test_claude_permission_refuses_unexpected_settings(cli, claude_home, content):
    claude_home.mkdir()
    (claude_home / "settings.json").write_text(content)
    with pytest.raises(SystemExit):
        cli.claude_permission("install")
    assert (claude_home / "settings.json").read_text() == content


def test_claude_permission_writes_through_symlinked_settings(cli, claude_home, tmp_path):
    claude_home.mkdir()
    real = tmp_path / "dotfiles-settings.json"
    real.write_text("{}")
    (claude_home / "settings.json").symlink_to(real)
    cli.claude_permission("install")
    assert (claude_home / "settings.json").is_symlink()
    assert json.loads(real.read_text())["permissions"]["allow"] == [cli.CLAUDE_PERMISSION]


def test_skills_install_hints_and_manages_claude_permission(cli, tmp_path, claude_home, capsys, root, monkeypatch):
    monkeypatch.setattr(cli, "SKILL_SOURCE", root / "skills/linux-window")
    cli.skills("install", "claude", tmp_path)
    assert "--claude-permission" in capsys.readouterr().out
    assert not (claude_home / "settings.json").exists()
    cli.skills("install", "claude", tmp_path, claude=True)
    assert cli.CLAUDE_PERMISSION in _settings(claude_home)["permissions"]["allow"]
    cli.skills("uninstall", "claude", tmp_path, claude=True)
    assert _settings(claude_home)["permissions"]["allow"] == []


def test_parser_accepts_claude_permission_flag(cli):
    args = cli.build_parser().parse_args(["skills", "install", "--claude-permission"])
    assert args.claude_permission is True


def test_claude_permission_creates_private_config_dir_and_marker(cli, claude_home):
    cli.claude_permission("install")
    assert claude_home.stat().st_mode & 0o777 == 0o700
    assert (claude_home / "settings.json").stat().st_mode & 0o777 == 0o600
    assert (claude_home / cli.CLAUDE_PERMISSION_MARKER).stat().st_mode & 0o777 == 0o600


def test_claude_permission_reports_unreadable_settings(cli, claude_home):
    (claude_home / "settings.json").mkdir(parents=True)
    with pytest.raises(SystemExit, match="cannot read"):
        cli.claude_permission("install")


def test_compositor_command_parses_and_uses_shipped_manifest(cli):
    args = cli.build_parser().parse_args(["compositor", "install", "--desktop", "kde"])
    assert (args.action, args.desktop, args.sources) == ("install", "kde", False)
    assert cli.MANIFEST == cli.KIT / "compositor-manifest.json"
    assert "compositor" in cli.build_parser().format_help()


def test_cli_no_longer_reads_debs_from_the_kit(root):
    text = (root / "integrations/npm/bin/linux-native-computer-use").read_text()
    assert "packages/" not in text and ".deb\"" not in text
