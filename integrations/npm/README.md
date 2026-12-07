# Linux Native Computer Use

**Let an AI agent work in one Linux window you choose, while you keep typing in another.** You pick the window in a native dialog; the agent reads its controls, presses buttons and fills in fields in the background. Works with Codex and with any MCP client (Claude Code, Cursor, VS Code, Goose …). Stop it any time with `codex-window stop` or the notification's Stop button.

## Install

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup     # installs codex-window under ~/.local (no sudo, no install scripts)
linux-native-computer-use doctor    # checks prerequisites and explains fixes
```

Needs Linux x86-64 with system Python 3.11+, PyGObject, GTK 4 and AT-SPI (`sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0`). Add `~/.local/bin` to your PATH if needed. The patched compositor packages and preview target Debian 13 amd64.

## Use with Codex

```sh
gnome-calculator &
codex-window --prompt "Use the Calculator buttons to compute 24 times 7 and verify the result."
```

## Use with Claude Code or any MCP client

```sh
claude mcp add linux-window -- ~/.local/bin/codex-window mcp
linux-native-computer-use mcp-config    # JSON for Claude Desktop, Cursor, VS Code, Goose ...
```

Tools: `window_select` (you pick the window), `window_observe`, `window_press`, `window_set_text`, `window_status`, `window_release`. [MCP guide](https://github.com/mosesmrima/linux-native-computer-use/blob/main/docs/mcp.md) · [Troubleshooting](https://github.com/mosesmrima/linux-native-computer-use/blob/main/docs/troubleshooting.md)

## Commands

| Command | Purpose |
| --- | --- |
| `setup [--prefix DIR]` | Install or update the per-user host |
| `doctor [--json]` | Read-only diagnostics with fixes |
| `mcp` / `mcp-config` | Run the MCP server / print client configuration |
| `uninstall` | Remove the per-user host |
| `verify` / `kit-path` | Check the bundled kit / print its location |
| `preview`, `run`, `codex` | Nested GNOME desktop for trying compositor mode |

## Try GNOME in a second desktop

```sh
linux-native-computer-use preview
```

Keep that terminal open. The preview requires Debian GNOME Shell 48.7-0+deb13u2 and libmutter-16-0 48.7-0+deb13u1. It opens a nested desktop in a window using Xephyr, Bubblewrap, PipeWire and the patched Mutter library. In another terminal, set `session` to the directory the preview printed, then open an app and Codex inside it.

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

The [GitHub repository](https://github.com/mosesmrima/linux-native-computer-use) contains the source and tests. Original project code is GPL-3.0-or-later. The installed npm package includes LICENSE, THIRD_PARTY.md and bom.cdx.json. The kit contains corresponding sources for the patched compositors and their Debian copyright manifests.
