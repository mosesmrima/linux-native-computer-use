# Security policy

This project gives an AI model access to a window on your desktop, so security reports are taken seriously.

## Reporting a vulnerability

Please **do not open a public issue**. Report privately through [GitHub private vulnerability reporting](https://github.com/mosesmrima/linux-native-computer-use/security/advisories/new). If that form is unavailable, open an issue titled "Security contact request" **without details** and the maintainer will reach out. Include the version (`linux-native-computer-use --version`), your desktop (`linux-native-computer-use doctor --json`) and steps to reproduce. You should get an acknowledgement within a week. Fixes are released as a new npm version and credited in the advisory unless you prefer otherwise.

## Supported versions

Only the latest npm release receives fixes.

## Security model

What a grant allows, in each mode:

| Mode | Who chooses the target | What the model can do | How access ends |
| --- | --- | --- | --- |
| Agent commands (`linux-window`) and accessibility turns (`codex-window --prompt`) | The operator, in a native chooser | Read the window's accessible controls and text, including the app's own dialogs and menus; press, toggle, select, set values, scroll and edit fields; send allow-listed keys only while that window is active (desktop shortcuts are refused); take screenshots of that window only. No global pointer input | `codex-window stop`, the notification's Stop action, the window closing, end of the turn, `linux-window release`, or 30 idle minutes |
| Compositor (`--compositor`) | The operator, in the patched compositor's picker | See, click and type in that one surface, routed by the compositor | The desktop's Stop control, human takeover, `codex-window stop` |
| Visual Qt bridge (`--visual`) | The operator, then the app's own confirmation dialog | Window image, clicks and text in a bridge-enabled Qt app | `codex-window stop`, the app's Stop menu item |
| Monitor (`--monitor`) | The operator, in the XDG portal dialog | See the whole shared monitor and send input to the focused app | The portal's Stop Screen Sharing / End action |

Design choices that limit exposure:

- **No silent access.** Nothing is reachable before the operator picks a window or marks an app **Remember this app** in the chooser. No command lets an agent choose a window on the operator's behalf or add a remembered app.
- **Scoped engine.** `codex-window` turns run a dedicated Codex App Server with the shell tool, web search, plugins, hooks and ambient MCP servers disabled, and without desktop sockets in its environment.
- **Private session sockets.** `linux-window` sessions listen on Unix sockets in a 0700 directory under `$XDG_RUNTIME_DIR` and answer only peers running as the same user. Any process of that user can drive an active session, so release sessions when done (idle sessions end after 30 minutes).
- **One writer per window.** A per-window lock stops two controllers from editing the same window.
- **Protected fields.** Password fields are never observed or edited through accessibility (screenshots show what is visible).
- **Verified downloads.** Bundled and downloaded archives are checked against pinned SHA-256 digests. npm releases are built in GitHub Actions with provenance and scanned for secrets.

Known risks you should weigh:

- **Prompt injection.** Text inside the window reaches the model. A malicious page or document can try to steer it. Prefer windows whose content you trust, and watch the turn.
- **Data sent to your model provider.** Window text (and images in visual/compositor modes) goes to the model you configured.
- **Sandbox exceptions.** `skills install --codex-rule` lets Codex run the `linux-window` subcommands outside its sandbox, and `skills install --claude-permission` lets Claude Code run them without asking. `linux-window` never runs a command the agent names. It can start an installed desktop app only through `open`, after you click Allow in a dialog that shows the command and its `.desktop` file, and then you still pick the window in the chooser. Grants skip the chooser only for apps you marked **Remember this app** yourself (list and revoke them with `linux-window grants`).
- **Screenshots.** `linux-window screenshot` sends pixels of the approved window to your model provider. Password filtering applies to accessibility reads, not to images, so a revealed password is visible in a screenshot. On Wayland the portal cannot be told which window to offer: pick the one you approved.
- **Monitor mode is broad.** It shares a whole monitor and the foreground seat. Use it only when needed.
- **Patched compositors** are experimental builds of Mutter and KWin. Install them only if you need compositor mode, and use the session helpers' `rollback` to undo.
