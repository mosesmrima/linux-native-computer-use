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
