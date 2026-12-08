# Linux Native Computer Use

**Let an AI agent work in one Linux window you choose, while you keep typing in another.** You pick the window in a native dialog; the agent reads its controls, presses buttons and fills in fields in the background. Works natively with any coding agent that runs shell commands (Claude Code, Codex, Gemini CLI, Cursor, Copilot, opencode, Goose, Amp, Windsurf) through a bundled Agent Skill. Stop it any time with `codex-window stop` or the notification's Stop button.

## Install

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup            # installs linux-window + codex-window in ~/.local/bin (no sudo, no install scripts)
linux-native-computer-use skills install   # installs the agent skill in ~/.agents/skills and ~/.claude/skills
linux-native-computer-use doctor           # checks prerequisites and explains fixes
```

Needs Linux x86-64 or arm64 with system Python 3.11+, PyGObject, GTK 4 and AT-SPI (`sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0`). Add `~/.local/bin` to your PATH if needed. On arm64, `setup` downloads the agent-desktop 1.4.0 aarch64 archive from its upstream GitHub release and verifies the SHA-256 pinned in this package; x86-64 installs offline. The optional patched compositor packages and the preview target Debian 13 amd64.

## Use from your agent

Ask your agent, for example *"use the Calculator to compute 24 × 7"*. It follows the skill:

```sh
linux-window select          # a chooser opens; you pick the window
linux-window observe         # controls, text and handles as JSON
linux-window press HANDLE    # or: linux-window set-text HANDLE 'value'
linux-window release
```

Or run a dedicated, locked-down Codex turn: `codex-window --prompt "Use the Calculator buttons to compute 24 times 7"`. [Agent guide](https://github.com/mosesmrima/linux-native-computer-use/blob/main/docs/agents.md) · [Troubleshooting](https://github.com/mosesmrima/linux-native-computer-use/blob/main/docs/troubleshooting.md)

## Commands

| Command | Purpose |
| --- | --- |
| `setup [--prefix DIR]` | Install or update the per-user host |
| `doctor [--json]` | Read-only diagnostics with fixes |
| `skills install\|uninstall\|list [--target agents\|claude] [--project DIR]` | Install the agent skill |
| `uninstall` | Remove the per-user host |
| `verify` / `kit-path` | Check the bundled kit / print its location |
| `compositor list\|download\|install [--desktop gnome\|kde]` | Optional patched compositor: download from GitHub Releases, verify by SHA-256, print the `sudo apt-get install` command |
| `preview`, `run`, `codex` | Nested GNOME desktop for trying compositor mode |

## Try GNOME in a second desktop

```sh
linux-native-computer-use preview
```

The preview downloads and verifies the GNOME compositor package on first use. Keep that terminal open. The preview requires Debian GNOME Shell 48.7-0+deb13u2 and libmutter-16-0 48.7-0+deb13u1. It opens a nested desktop in a window using Xephyr, Bubblewrap, PipeWire and the patched Mutter library. In another terminal, set `session` to the directory the preview printed, then open an app and Codex inside it.

```sh
session=/tmp/codex-window-lab.EXAMPLE
linux-native-computer-use run "$session" gnome-calculator &
linux-native-computer-use codex "$session"
```

Sign in to the separate Codex profile. The local Computer (Wayland) plugin starts a dedicated Codex turn with a compositor picker. Backend tests covered foreground typing on the pinned GNOME and KDE builds. End-to-end selection from the signed-in desktop composer still needs verification.

For KDE, desktop-wide opt-in, rollback, recording, system prerequisites, and reconstruction of the matching compositor sources, open the full guide.

```sh
less "$(linux-native-computer-use kit-path)/README.md"
```

## Source and license

The [GitHub repository](https://github.com/mosesmrima/linux-native-computer-use) contains the source and tests. Original project code is GPL-3.0-or-later. The installed npm package includes LICENSE, THIRD_PARTY.md and bom.cdx.json, which inventories what the npm package ships.

The patched compositor packages are not part of the npm package. They are assets of the repository's [`compositor-vN` GitHub Releases](https://github.com/mosesmrima/linux-native-computer-use/releases), and each release publishes the corresponding sources next to the binaries: the Debian source packages (`.dsc`, upstream and Debian patch archives) and `native-window-control-project-source_*.tar` with the project's compositor patches, picker and packaging, plus `SHA256SUMS` and a CycloneDX `bom.cdx.json`. `linux-native-computer-use compositor download --sources` fetches and verifies them. GitHub shows `~` and `+` in those file names as `.`; the CLI saves them under the Debian names that the `.dsc` files refer to. The Debian packages carry their copyright manifests.
