# Contributing

Thanks for helping. This project lets AI agents operate **one window the person at the computer chose**, while they keep working elsewhere. Every change should keep that promise: access is granted explicitly, scoped to one window, and revocable at any time.

## Ways to help

- **Try it and report.** Run `linux-native-computer-use doctor` and open an issue with its `--json` output. Reports from other distributions, desktops and applications are especially useful.
- **Improve the docs.** Fix anything that confused you. Small PRs are welcome.
- **Fix bugs or add features.** For larger changes (a new desktop, distribution, adapter or agent command), open an issue first so we can agree on the consent and revocation model.

## Repository layout

| Path | What it is |
| --- | --- |
| `desktop_control/` | Python host: AT-SPI semantics, portals, PipeWire capture, libei input, Codex App Server client, `linux-window` sessions, `doctor` |
| `integrations/codex-window` | The installed `codex-window` command |
| `integrations/install-window` | Per-user installer used by `linux-native-computer-use setup` |
| `integrations/npm/` | The npm package wrapper (`linux-native-computer-use` CLI) |
| `integrations/release/` | Release assembly, SBOM, registry checks and secret scan |
| `skills/linux-window/` | The Agent Skill shipped to every harness (keep the Codex plugin copy identical) |
| `.claude-plugin/`, `.agents/plugins/`, `gemini-extension.json` | Claude Code, Codex and Gemini CLI plugin manifests |
| `integrations/codex-marketplace/` | The Codex plugin ("Computer (Wayland)") |
| `native/` | C/C++ sources and patches for Mutter, KWin, GTK and the Qt bridge. **Pinned release inputs** (see below) |
| `tests/unit/` | Fast unit tests, no desktop needed |
| `tests/` (rest) | Integration smoke tests that start disposable GNOME/KDE sessions |
| `docs/` | Design notes, verification results and release procedure |

## Development setup

On Debian 13 (other distributions work for most host code):

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0 python3-pytest shellcheck
git clone https://github.com/mosesmrima/linux-native-computer-use.git
cd linux-native-computer-use
/usr/bin/python3 -m desktop_control doctor
```

The host always runs on the **system** Python (`/usr/bin/python3`) because it needs Debian's PyGObject. Do not install it with pip.

Run your working copy:

```sh
/usr/bin/python3 -m desktop_control --help
/usr/bin/python3 -m desktop_control codex-window --prompt "Read the selected window"
/usr/bin/python3 -m desktop_control window select # agent commands (linux-window)
```

Install your working copy as the user host (replaces `~/.local/bin/codex-window`):

```sh
make install-window
```

## Checks

Run these before opening a PR. CI runs the same ones.

```sh
uvx ruff check .                       # or: pipx run ruff check .
/usr/bin/python3 -m pytest             # unit tests in tests/unit
shellcheck -S warning integrations/package-npm integrations/release/scan ...
```

Building the release locally reproduces the npm tarball byte-for-byte checks that CI performs:

```sh
python3 integrations/release/prepare-inputs.py
integrations/package-npm
```

`tests/e2e_linux_window.sh` drives `linux-window` end to end like an agent (select as the human in the chooser, press 2 4 × 7 =, expect 168, release). It runs on your current desktop, or with `--headless` on a private Xvfb + D-Bus + AT-SPI desktop (needs `xvfb openbox x11-utils gnome-calculator`), as CI does. Set `DESKTOP_CONTROL_AGENT_DESKTOP` to the agent-desktop binary to test the default Vercel adapter; otherwise it falls back to `--accessibility atspi`. The JSON that `linux-window` prints is pinned by golden files in `tests/unit/fixtures/contracts/`.

`tests/e2e_wayland.sh` is the Wayland counterpart. It runs every `linux-window` command against GNOME Calculator and `tests/gtk_actions_fixture.py` in a disposable headless GNOME Shell with its own portal and PipeWire, so it works from any login. See [docs/wayland.md](docs/wayland.md).

Changes to real desktop behaviour also need a smoke test on a disposable desktop, for example `tests/run_headless_semantics.sh` (GNOME) or `tests/run_headless_kde.sh`. The README and [docs/verification.md](docs/verification.md) list the environment variables that enable each scenario. Mention which ones you ran in the PR.

## Style

- Python 3.11+, standard library first. Type hints on new functions. Keep new lines within 120 columns.
- Prefer small modules; keep desktop imports (`gi`) out of modules that can be pure, so they stay unit-testable (see `window_cli.py`, `doctor.py`).
- Errors shown to people should say what to do next. Never print window content, credentials or tokens in logs.
- Shell scripts: POSIX `sh` with `set -eu` unless they need bash.

## Native inputs are pinned

Files under `native/mutter-window-control/`, `native/kwin-window-control/`, `native/gtk-window-identity/`, plus `integrations/package-compositor`, `integrations/window-control-session` and `docs/compositor-login.md`, are inputs to the prebuilt Debian packages. The release refuses to publish if they differ from the qualified baseline. Changing them requires rebuilding and re-qualifying the packages (see [docs/compositor-trial.md](docs/compositor-trial.md) and [docs/publishing.md](docs/publishing.md)); please discuss in an issue first.

## Commits and pull requests

- Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `ci:`.
- Keep PRs focused, describe how you tested, and update `CHANGELOG.md` under **Unreleased** for user-visible changes.
- Releases happen when a maintainer bumps `integrations/npm/package.json` on `main`; see [docs/publishing.md](docs/publishing.md).

By contributing you agree that your contributions are licensed under [GPL-3.0-or-later](LICENSE) and that you follow the [Code of Conduct](CODE_OF_CONDUCT.md).
