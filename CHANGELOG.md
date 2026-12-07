# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/). Versions match the [npm package](https://www.npmjs.com/package/linux-native-computer-use).

## [Unreleased]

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
