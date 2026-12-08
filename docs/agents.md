# Use it from any coding agent

Coding agents (Claude Code, Codex, Gemini CLI, Cursor, GitHub Copilot, opencode, Goose, Amp, Windsurf and others) can all run shell commands. `linux-window` is a plain command, and a bundled **Agent Skill** tells each agent how to use it. The agent's own model does the work. No extra server or protocol layer is involved.

## Install

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup            # installs linux-window and codex-window in ~/.local/bin
linux-native-computer-use skills install   # installs the linux-window skill for your agents
linux-native-computer-use doctor
```

`skills install` copies the skill to two places:

| Location | Read by |
| --- | --- |
| `~/.agents/skills/linux-window` | Codex, Gemini CLI, opencode, Cursor, GitHub Copilot (CLI and VS Code), Goose, Amp, Windsurf |
| `~/.claude/skills/linux-window` | Claude Code (also opencode, Cursor, Copilot in VS Code, Goose, Amp) |

Use `--target agents` or `--target claude` to install only one of them. Use `--project DIR` to install into a repository's `.agents/skills` and `.claude/skills` instead. Start a new agent session afterwards.

### Sandboxed harnesses (Codex)

Codex runs shell commands in a sandbox that blocks every Unix socket, including the desktop session bus, so `linux-window` can't reach the desktop from inside it. Allow just this command to run outside the sandbox:

```sh
linux-native-computer-use skills install --codex-rule
```

This writes `~/.codex/rules/linux-window.rules`, an exec-policy `prefix_rule` that allows only the window subcommands (`select`, `observe`, `press`, `set-text`, `screenshot`, `status`, `release`, `sessions`) of `linux-window` or `~/.local/bin/linux-window`. The `linux-window` name cannot launch programs or start Codex turns. The window chooser still asks you every time. Remove it with `skills uninstall --codex-rule`. Without the rule, Codex in on-request approval mode can still ask you to approve each unsandboxed `linux-window` call. Other harnesses with optional sandboxes, such as Claude Code's sandbox mode, need the same exception.

### Install through a harness's plugin system instead

| Harness | Command |
| --- | --- |
| Claude Code | `/plugin marketplace add mosesmrima/linux-native-computer-use`, then `/plugin install linux-window@linux-native-computer-use` |
| Codex | `codex plugin marketplace add mosesmrima/linux-native-computer-use`, then enable **Computer (Wayland)** |
| Gemini CLI | `gemini extensions install https://github.com/mosesmrima/linux-native-computer-use` |
| GitHub Copilot CLI | `copilot plugin marketplace add mosesmrima/linux-native-computer-use` |

The plugins contain only the skill. You still need `setup` to install the `linux-window` command itself.

## How an agent uses it

```sh
linux-window select [--pid PID]      # a native chooser opens; you pick the window
linux-window observe                 # JSON: controls, text, button/editable handles
linux-window press HANDLE
linux-window set-text HANDLE 'value' # or: printf '%s' "$v" | linux-window set-text HANDLE -
linux-window screenshot [--max-width N]  # PNG of the window; prints its path
linux-window status | sessions
linux-window release
```

`select` starts a small background process that holds the grant for that one window. Later commands talk to it over a private Unix socket in `$XDG_RUNTIME_DIR` (mode 0700, same-user peers only). Every command prints JSON on stdout. Errors go to stderr with exit status 1.

### Screenshots

`linux-window screenshot` writes a PNG of the approved window only (never the whole screen) to the session's private runtime directory (mode 0600; the last 3 are kept; all are removed when the session ends) and prints `{path, width, height, source}`, so vision-capable agents can read apps with poor accessibility.

- **X11** (`source: "x11"`): reads the approved window's own pixels through libX11. The window is matched to the approved AT-SPI window by process ID and title; an ambiguous match is refused. Capture requires a compositing manager (GNOME always runs one; KDE does unless compositing is turned off), so covering windows never appear in the image; it is refused otherwise. Full-screen windows are refused too, because a compositor may draw them straight to the screen. Minimized and partly off-screen windows, and sandboxed (Flatpak/Snap) apps, whose window process ID differs, cannot be captured this way.
- **Wayland, or X11 fallback** (`source: "portal"`): the desktop's ScreenCast portal asks you once per session which window to share. The portal cannot be told which window to offer, so **pick the same window you approved**: if you pick another one, the agent sees that window instead. The restore token is kept in memory only. If you cancel the dialog or leave it unanswered (45 s), it is not shown again for that session.

Handles are single-use, so the agent must run `observe` again after each action. Password fields are never exposed.

Sessions belong to your user account, not to one agent: any program running as you can use an active session, just as it could use your desktop directly. Release sessions when you're done; idle ones end after 30 minutes. Several agents can each hold their own window at the same time. Each window accepts one controller. Pass `--session ID` or set `LINUX_WINDOW_SESSION` when more than one session is active.

## Ending access

Any of these ends access immediately. The next command reports it.

- `linux-window release`
- `codex-window stop [SESSION_ID]`, from any terminal
- the **Stop window access** button on the desktop notification
- closing the window
- 30 idle minutes (change with `select --idle-minutes N`)

## Dedicated Codex turns

`codex-window --prompt "TASK"` doesn't use your agent at all. It picks a window and runs a separate, locked-down Codex turn on it: no shell, plugins, hooks or web access. On the matching patched compositor, `codex-window --compositor --prompt …` adds pixel-level control. See the [README](../README.md#modes).

## Limits

- Controls must be exposed through accessibility. Canvas-drawn or custom widgets may show little.
- An observation lists up to 192 elements.
- The bundled Vercel adapter is the tested default. Some GTK 4 widgets accept direct AT-SPI actions (`select --accessibility atspi`) without applying them.
