# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/). Versions match the [npm package](https://www.npmjs.com/package/linux-native-computer-use).

## [Unreleased]

## [0.4.0] - 2026-12-08

### Added
- `linux-native-computer-use compositor list|download|install`. Compositor packages and their GPL sources are GitHub Release assets (`compositor-vN`), selected for this distro and architecture from `integrations/release/compositor-manifest.json` and SHA-256-verified before use. The publish workflow refuses to release npm until those assets verify.
- **arm64 (aarch64) support for agent commands.** `setup` downloads the matching agent-desktop build, pinned by SHA-256. `doctor` reports the architecture and available compositor builds.
- Containerized compositor build workflow for Debian 13 arm64 and Ubuntu 25.04 amd64/arm64, with patch ports for Mutter 48.1 and KWin 6.3.4. These builds are experimental and not yet published as release assets.
- Wayland end-to-end test (`tests/e2e_wayland.sh`, nested GNOME session), plus a non-blocking CI job. Fixed Wayland screenshot cropping for padded row strides.
- `docs/upstream/`: a design for a desktop-neutral window-control portal, draft merge requests for Mutter, KWin and xdg-desktop-portal, and our patches as reviewable series. Nothing has been submitted yet.

### Changed
- The npm package dropped from about 34 MB to 3.9 MB: compositor packages and Debian sources are no longer bundled.

## [0.3.0] - 2026-12-08

### Added
- **More actions on the approved window.** `click`, `toggle`, `check`, `uncheck`, `select-option`, `expand`, `collapse`, `scroll`, `set-value` and `clear` work on any actionable element. `observe` now gives each element a `handle` plus the `actions` it accepts (the old `button`/`editable` keys remain). Everything stays headless: actions that would need focus, a raised window or the real pointer are refused with `POLICY_DENIED`.
- **`key`** sends an allow-listed key or chord only while the approved window (or its dialog) is active. Desktop shortcuts are always refused: any ctrl+alt chord, alt with a non-letter key, and every key bound in GNOME's window-manager, shell, media and custom shortcuts.
- **`wait`** blocks, for at most 30 seconds, until text or one of the app's own surfaces (dialog, alert, menu, popover) appears or goes away.
- **The app's own dialogs.** `observe` includes the approved window's dialogs, alerts and menus (rows with `surface`), so flows such as a Save dialog can be finished. Other main windows of the app are never included.
- **Verified actions.** Every mutating command adds `effect` (`verified`, short `changed` diffs, `added`/`removed`, `waited_ms`, and `text_matches` for `set-text`) by comparing the window before and after, polling for up to 1 s. Turn it off per session with `select --no-verify`.
- **Remembered apps.** The chooser has a **Remember this app** switch that only the person can turn on. `select --app APP` then skips the chooser when exactly one window of that app is open; the notification with Stop, idle timeout and revocation still apply. `grants` lists remembered apps and `grants --revoke APP` forgets one. Records expire after 30 days.
- **`screenshot`** writes a PNG of the approved window only, never the whole screen. On X11 it reads the window's own pixels; on Wayland, or when that fails, it uses the ScreenCast portal, which asks once per session. Files are private (0600), the last 3 are kept, and all are removed when the session ends. `--max-width` downscales.
- **`apps` and `open APP_ID`.** `open` shows a confirmation dialog (default Deny; it shows the command the app runs and the `.desktop` file it comes from) before starting an installed desktop app, then opens the chooser for that app's window. Terminal emulators and terminal apps are never offered. No paths, files, URLs or arguments are accepted.
- **Tray indicator.** While a grant is active, a StatusNotifierItem shows which window an agent controls and offers "Stop agent access" (KDE Plasma, and GNOME with the AppIndicator extension, as on Ubuntu). The desktop notification remains. `doctor` reports whether a tray host is available.
- `skills install --claude-permission` adds `Bash(linux-window:*)` to Claude Code's allowed permissions; `skills uninstall --claude-permission` removes only that entry.
- End-to-end CI job: a headless Xvfb desktop, GNOME Calculator driven through `linux-window` until it reads 168 (`tests/e2e_linux_window.sh`, which also runs on a live desktop). Golden JSON contract tests for the command output.

### Changed
- `linux-window` commands come from one operation registry (`desktop_control/window_ops.py`); a new capability is one `ops_*.py` module.
- Handles always start with `h`, so shells and argument parsers cannot mistake them for options.

## [0.2.0] - 2026-12-08

### Added
- **Native support for any coding agent.** New `linux-window` commands (`select`, `observe`, `press`, `set-text`, `status`, `sessions`, `release`) let Claude Code, Codex, Gemini CLI, Cursor, GitHub Copilot, opencode, Goose, Amp, Windsurf or a person drive one operator-approved window from a shell. `select` opens the native chooser. A background session then holds the grant until release, revocation, window close or 30 idle minutes.
- **Agent Skill** (`skills/linux-window/SKILL.md`), installed by `linux-native-computer-use skills install` into `~/.agents/skills` and `~/.claude/skills`. Also shipped as a Claude Code plugin marketplace (`.claude-plugin/`), a Gemini CLI extension (`gemini-extension.json`), and inside the Codex plugin.
- **`doctor`**: read-only diagnostics that suggest fixes. Checks the platform, session, Python, GObject introspection, AT-SPI, portal, Codex, the installed host and compositor versions. `--json` output for bug reports. Available as `linux-native-computer-use doctor`, `codex-window doctor` and `python3 -m desktop_control doctor`.
- `skills install --codex-rule` writes a Codex exec-policy rule so Codex's sandbox lets `linux-window` reach the desktop. `select` now explains when a sandbox blocks the desktop bus instead of failing silently.
- npm CLI: `skills` and `uninstall` commands, examples in `--help`, next steps after `setup`.
- `codex-window --version`.
- Unit test suite (`tests/unit`), CI for lint, ShellCheck, unit tests and package builds on every pull request, Dependabot for Actions.
- `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and PR templates, troubleshooting guide.

### Changed
- `setup` removes older host releases left behind by previous installs.
- Monitor (`--monitor`) turns now use the same isolated Codex engine as window turns, without ambient plugins, hooks or MCP servers.
- The publish workflow no longer fails on `main` when shipped files change without a version bump; it warns and publishes nothing.

### Fixed
- Pipelined Sky requests could run re-entrantly during an input hold and reply out of order.
- Unexpected errors in a Sky request left the client waiting forever; it now always receives a reply.
- The window chooser aborted if an application exited while it was opening.
- A compositor that already ended the grant could mask the original error during teardown.
- Visual bridge socket polling no longer fails for file descriptors above 1023.
- Clearer errors for a missing archive member and for prerelease `latest` tags during release checks.

## [0.1.1] - 2026-12-07

### Added
- Publishing from `main` with npm provenance; GPL-3.0-or-later licensing of original code.

## [0.1.0] - 2026-12-07

- First public release of the Debian 13 amd64 kit.

[Unreleased]: https://github.com/mosesmrima/linux-native-computer-use/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/mosesmrima/linux-native-computer-use/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/mosesmrima/linux-native-computer-use/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/mosesmrima/linux-native-computer-use/releases/tag/v0.1.0
