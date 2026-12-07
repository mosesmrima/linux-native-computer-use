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
    for command in ("setup", "doctor", "mcp", "mcp-config", "uninstall", "verify", "preview"):
        assert command in text
    assert "claude mcp add" in text


def test_mcp_config(cli, tmp_path, capsys):
    cli.mcp_config(tmp_path)
    config = json.loads(capsys.readouterr().out)
    server = config["mcpServers"]["linux-window"]
    assert server == {"command": str(tmp_path / "bin/codex-window"), "args": ["mcp"]}


def test_uninstall_removes_only_owned_files(cli, tmp_path, capsys):
    release = tmp_path / cli.INSTALL_DIR / "window-1"
    release.mkdir(parents=True)
    (release / "codex-window").write_text("")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/codex-window").symlink_to(release / "codex-window")
    cli.uninstall(tmp_path)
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
