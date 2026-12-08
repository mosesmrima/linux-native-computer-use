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

This writes `~/.codex/rules/linux-window.rules`, an exec-policy `prefix_rule` that allows only the window subcommands (`select`, `observe`, `press`, `set-text`, the element actions `click`, `toggle`, `check`, `uncheck`, `select-option`, `expand`, `collapse`, `scroll`, `set-value`, `clear`, plus `key`, `wait`, `screenshot`, `status`, `release`, `sessions`, `grants`, `apps`, `open`) of `linux-window` or `~/.local/bin/linux-window`. The `linux-window` name cannot run commands or start Codex turns; it can start an installed desktop app only through `open`, after you click Allow (see Opening apps). The window chooser still asks you every time, unless you turned on **Remember this app** for that app. Remove it with `skills uninstall --codex-rule`. Without the rule, Codex in on-request approval mode can still ask you to approve each unsandboxed `linux-window` call. Other harnesses with optional sandboxes, such as Claude Code's sandbox mode, need the same exception.

### Claude Code: skip the prompt for each command

By default Claude Code asks you to approve every `linux-window` command. To allow just this command:

```sh
linux-native-computer-use skills install --claude-permission
```

This adds `"Bash(linux-window:*)"` to `permissions.allow` in `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`), creating the file if needed. Everything else in the file is kept, the write is atomic, and running it twice changes nothing. The `linux-window` name only reaches the window subcommands, and the chooser still asks you to pick the window every time. `skills uninstall --claude-permission` removes only the entry this package added (it records that in a marker file next to `settings.json`); an entry you added yourself stays. `skills list --claude-permission` shows the current state.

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
linux-window toggle|check|uncheck|click|expand|collapse|clear HANDLE
linux-window select-option HANDLE 'Blue' | set-value HANDLE 40 | scroll HANDLE --direction down
linux-window key escape              # only while the selected window is the active one
linux-window wait --surface dialog | --text 'Saved'   # bounded, at most 30 s
linux-window screenshot [--max-width N]  # PNG of the window; prints its path
linux-window status | sessions
linux-window release
```

`select` starts a small background process that holds the grant for that one window. Later commands talk to it over a private Unix socket in `$XDG_RUNTIME_DIR` (mode 0700, same-user peers only). Every command prints JSON on stdout. Errors go to stderr with exit status 1.

Handles are single-use, so the agent must run `observe` again after each action. Each actionable element lists the commands it accepts in `actions`. `observe` also includes the application's own open dialogs, alerts and menus for the selected window (rows with `surface`), but never its other ordinary windows. Everything is semantic and headless: an action that would need focus, a raised window or the real pointer is refused with `POLICY_DENIED`, and `key` is refused unless the selected window (or its dialog) is already the active window. Chords the desktop itself would act on (any ctrl+alt chord, alt with a non-letter key such as alt+tab or alt+f2, and every key bound in your GNOME window-manager, shell or custom keyboard shortcuts) are never sent. Password fields are never exposed.

`press` and `set-text` verify their effect: the session reads a compact witness of the window (roles, names, bounded values and action-relevant states) before the action, then polls it for up to one second afterwards and adds `effect` to the result: `verified`, short `changed` diffs, `added`/`removed` counts, `waited_ms`, and for `set-text` a read-back `text_matches`. When agent-desktop reports its own effect it appears as `effect.adapter`. On this machine (GNOME Calculator, GTK4) the check added roughly 100-150 ms per command. `select --no-verify` turns it off for the session.

### Screenshots

`linux-window screenshot` writes a PNG of the approved window only (never the whole screen) to the session's private runtime directory (mode 0600; the last 3 are kept; all are removed when the session ends) and prints `{path, width, height, source}`, so vision-capable agents can read apps with poor accessibility. Password filtering applies to `observe`, not to images: a screenshot shows whatever is visible, including a revealed password.

- **X11** (`source: "x11"`): reads the approved window's own pixels through libX11. The window is matched to the approved AT-SPI window by process ID and title; an ambiguous match is refused. Capture requires a compositing manager (GNOME always runs one; KDE does unless compositing is turned off), so covering windows never appear in the image; it is refused otherwise. Full-screen windows are refused too, because a compositor may draw them straight to the screen. Minimized and partly off-screen windows, and sandboxed (Flatpak/Snap) apps, whose window process ID differs, cannot be captured this way.
- **Wayland, or X11 fallback** (`source: "portal"`): the desktop's ScreenCast portal asks you once per session which window to share. The portal cannot be told which window to offer, so **pick the same window you approved**: if you pick another one, the agent sees that window instead. The restore token is kept in memory only. If you cancel the dialog or leave it unanswered (45 s), it is not shown again for that session.

Sessions belong to your user account, not to one agent: any program running as you can use an active session, just as it could use your desktop directly. Release sessions when you're done; idle ones end after 30 minutes. Several agents can each hold their own window at the same time. Each window accepts one controller. Pass `--session ID` or set `LINUX_WINDOW_SESSION` when more than one session is active.

## Remembered apps

Turn on **Remember this app** in the chooser to let agents run `linux-window select --app APP` (or `select --pid PID`) for that application later without the chooser, as long as exactly one of its windows is open. You still get the notification with Stop, and every other limit below still applies. The app is identified by its executable (`/proc/PID/exe`, plus the script or bundle file for shared runtimes such as python3, GJS and Electron), never by window title; every app running that same file shares the record. If `grants.json` is unreadable the switch is hidden and the chooser works as before. Records live in `~/.config/native-linux-computer-use/grants.json` (mode 0600) and expire after 30 days; set `"settings": {"remember_days": N}` there (1–365) to change that. `linux-window grants` lists them and `linux-window grants --revoke APP` removes one; there is no command to add one. Agents that can write to your home directory outside a sandbox can also edit this file, just as they could already drive your desktop directly.

### Opening apps

`linux-window` never runs a command the agent names. `linux-window apps` lists installed desktop apps (hidden, no-display and terminal apps and terminal emulators are left out). `linux-window open APP_ID` shows a dialog, "Claude Code wants to open Calculator. Allow?", with the app ID, the command it runs and the .desktop file it comes from. Check those: an app name comes from a file any program running as you could have written. Deny is the default, and closing it or waiting 60 seconds also refuses. Only after you click **Allow** does the app start, with no files or arguments, and the chooser then offers only that app's windows. You still pick the window.

## Ending access

Any of these ends access immediately. The next command reports it.

- `linux-window release`
- `codex-window stop [SESSION_ID]`, from any terminal
- the **Stop window access** button on the desktop notification
- **Stop agent access** in the tray indicator's menu
- closing the window
- 30 idle minutes (change with `select --idle-minutes N`)

While a session is active, the daemon also shows a tray indicator (StatusNotifierItem) whose tooltip reads "Agent controlling *title* (*app*)" and whose menu offers **Stop agent access** and the session ID. KDE Plasma shows it natively; GNOME needs the AppIndicator extension. Without a tray, only the notification appears. `linux-native-computer-use doctor` reports which applies. `select` and `status` print `"tray_indicator": true` when a tray accepted it at select time (the value is not updated if a tray appears or goes away later).

## Dedicated Codex turns

`codex-window --prompt "TASK"` doesn't use your agent at all. It picks a window and runs a separate, locked-down Codex turn on it: no shell, plugins, hooks or web access. On the matching patched compositor, `codex-window --compositor --prompt …` adds pixel-level control. See the [README](../README.md#modes).

## Limits

- Controls must be exposed through accessibility. Canvas-drawn or custom widgets may show little.
- An observation lists up to 192 elements.
- The bundled Vercel adapter is the tested default. Some GTK 4 widgets accept direct AT-SPI actions (`select --accessibility atspi`) without applying them.
