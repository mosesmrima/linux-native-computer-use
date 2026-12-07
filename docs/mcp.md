# Use it from any MCP client

`codex-window mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server on standard input/output. Any MCP client (Claude Code, Claude Desktop, Cursor, VS Code, Codex, Goose, Gemini CLI, Zed and others) can operate **one window that you choose**, while you keep using the rest of your desktop.

It uses the accessibility (AT-SPI) mode, so it works on stock GNOME and KDE, on Wayland and X11, without the patched compositors.

## Install

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup
linux-native-computer-use doctor
```

## Connect a client

Use the absolute path: GUI clients often do not have `~/.local/bin` on `PATH`. `linux-native-computer-use mcp-config` prints the exact snippet for your machine.

**Claude Code**

```sh
claude mcp add linux-window -- ~/.local/bin/codex-window mcp
```

**Codex CLI**

```sh
codex mcp add linux-window -- ~/.local/bin/codex-window mcp
```

**Claude Desktop, Cursor, Windsurf, Goose and most other clients** (`mcpServers` JSON):

```json
{
  "mcpServers": {
    "linux-window": {
      "command": "/home/YOU/.local/bin/codex-window",
      "args": ["mcp"]
    }
  }
}
```

**VS Code** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "linux-window": { "type": "stdio", "command": "/home/YOU/.local/bin/codex-window", "args": ["mcp"] }
  }
}
```

Then ask, for example: *"Select the Calculator window and compute 24 × 7 with its buttons."*

## Tools

| Tool | Arguments | What it does |
| --- | --- | --- |
| `window_select` | `pid` (optional) | Opens the native chooser. **You** pick the window; the call waits until you choose or cancel. A new choice replaces the previous selection; cancelling keeps it. |
| `window_status` | – | Whether a window is selected and still approved. |
| `window_observe` | – | The window's accessible controls and text, with handles for buttons (`button`) and editable fields (`editable`). |
| `window_press` | `button` | Activates a button from the latest observation without moving the pointer or keyboard focus. |
| `window_set_text` | `editable`, `text` | Replaces the whole value of an editable field. |
| `window_release` | – | Ends access. |

Handles come from the most recent `window_observe` and become invalid after the window changes; observe again after every action. Password fields are never exposed.

## Stopping access

Any of these ends the grant immediately; the next tool call reports it and asks the client to select again:

- `codex-window stop` in a terminal (prints the session ID when several are active),
- the **Stop window access** button on the desktop notification,
- closing the window,
- `window_release`, or the client closing the server.

## Options

```sh
codex-window mcp --accessibility vercel   # default: bundled Vercel agent-desktop 1.4.0 adapter
codex-window mcp --accessibility atspi    # direct AT-SPI actions
```

`python3 -m desktop_control mcp` (from a checkout) defaults to `auto`: Vercel when `agent-desktop` is available, AT-SPI otherwise. The Vercel adapter is the tested default for GTK 4 applications; some GTK 4 widgets accept direct AT-SPI actions without applying them.

## Limits

- While the chooser is open the server answers no other requests. Clients with short request timeouts may give up if you take long to choose; raise the client's tool timeout if needed.
- One window per server process. Start more servers for more windows; each window accepts one controller at a time.
- Controls must be exposed through accessibility. Canvas-drawn or custom widgets may show little; use `codex-window --compositor` or `--visual` for pixel-level control.
- Observations list up to 192 elements of the window tree.

## Debugging

The server logs to standard error. Try it by hand:

```sh
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | ~/.local/bin/codex-window mcp
```

Or use the MCP Inspector: `npx @modelcontextprotocol/inspector ~/.local/bin/codex-window mcp`.
