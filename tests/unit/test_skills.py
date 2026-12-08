import json
import re


def frontmatter(text):
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert match, "SKILL.md needs YAML frontmatter"
    return dict(line.split(": ", 1) for line in match.group(1).splitlines())


def test_canonical_skill_frontmatter(root):
    meta = frontmatter((root / "skills/linux-window/SKILL.md").read_text())
    assert meta["name"] == "linux-window"
    assert 50 < len(meta["description"]) <= 1024


def test_codex_plugin_ships_the_same_skill(root):
    canonical = (root / "skills/linux-window/SKILL.md").read_text()
    codex = root / "integrations/codex-marketplace/plugins/computer/skills/linux-window/SKILL.md"
    assert codex.read_text() == canonical


def test_skill_mentions_every_cli_command(root):
    from desktop_control.window_cli import COMMANDS

    text = (root / "skills/linux-window/SKILL.md").read_text()
    for command in COMMANDS:
        assert f"linux-window {command}" in text


def test_manifest_versions_match(root):
    from desktop_control import __version__

    for path in (".claude-plugin/plugin.json", "gemini-extension.json", "integrations/npm/package.json",
                 "integrations/codex-marketplace/plugins/computer/.codex-plugin/plugin.json"):
        assert json.loads((root / path).read_text())["version"] == __version__, path
    marketplace = json.loads((root / ".claude-plugin/marketplace.json").read_text())
    assert marketplace["plugins"][0]["name"] == json.loads((root / ".claude-plugin/plugin.json").read_text())["name"]
