# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/). Versions match the [npm package](https://www.npmjs.com/package/linux-native-computer-use).

## [Unreleased]

## [0.2.0] - 2026-12-08

### Added
- **MCP server**: `codex-window mcp` (also `linux-native-computer-use mcp` and `python3 -m desktop_control mcp`) serves window-scoped tools over stdio to Claude Code, Cursor, VS Code, Codex, Goose and other MCP clients. Tools: `window_select`, `window_status`, `window_observe`, `window_press`, `window_set_text`, `window_release`. The operator still picks the window in the native chooser.
- **`doctor`**: read-only diagnostics with fixes for the platform, session, Python, GObject introspection, AT-SPI, portal, Codex, the installed host and compositor versions. `--json` output for bug reports. Available as `linux-native-computer-use doctor`, `codex-window doctor` and `python3 -m desktop_control doctor`.
- npm CLI: `mcp`, `mcp-config` and `uninstall` commands, examples in `--help`.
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
