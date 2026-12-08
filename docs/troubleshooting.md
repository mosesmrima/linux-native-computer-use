# Troubleshooting

Start with:

```sh
linux-native-computer-use doctor
```

It checks every prerequisite and prints the fix next to each problem. Attach `doctor --json` output to bug reports.

| Symptom | Cause and fix |
| --- | --- |
| `linux-window: command not found` (or `codex-window`) | `~/.local/bin` is not on `PATH`. Add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile, or use the absolute path. |
| `linux-native-computer-use: command not found` after `npm install -g` | npm's global bin directory is not on `PATH` (common with nvm). Run `npm bin -g` / `npm prefix -g` and add its `bin` to `PATH`. |
| `Namespace Gtk not available` / `Atspi not available` | Install the introspection packages: `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0`. The host uses `/usr/bin/python3`, not a pyenv, conda or Homebrew Python. |
| `No accessible application windows are available` | Accessibility is off or the app does not expose it. Run `gsettings set org.gnome.desktop.interface toolkit-accessibility true`, then restart the app. Qt apps may need `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`. |
| The chooser lists the app but controls are missing | The app draws custom widgets. Try `codex-window --compositor` (patched compositor) or `--visual` (Qt apps). Large windows are truncated at 192 elements. |
| A press reports `accepted` but nothing changes | Use the default Vercel adapter (`--accessibility vercel`); some GTK 4 widgets ignore direct AT-SPI actions. |
| `No window is selected. Run: select` | The session was released, revoked, timed out (30 idle minutes) or the window closed. Run `linux-window select` again. |
| The agent doesn't know about `linux-window` | Run `linux-native-computer-use skills install` and start a new agent session. Check with `linux-native-computer-use skills list`. |
| `Another native controller is using this exact window` | Another `codex-window` turn or `linux-window` session holds that window. End it with `linux-window release` or `codex-window stop`. |
| `The scoped Vercel adapter requires agent-desktop 1.4.0` | Rerun `linux-native-computer-use setup`. |
| `Install agent-desktop 1.4.0 or set DESKTOP_CONTROL_AGENT_DESKTOP` | You are running from a checkout. Use `--accessibility atspi`, or set `DESKTOP_CONTROL_AGENT_DESKTOP` to the bundled binary (`make install-window` installs one). |
| Codex turn fails with an authentication error | Sign in once with your Codex binary (`/usr/lib/chatgpt/resources/codex login` or `codex login`). The scoped turn reuses that login. |
| `GNOME preview needs gnome-shell 48.7-0+deb13u2` | The nested preview and compositor packages are built for exact Debian 13 package versions. Use agent commands or accessibility turns on other versions. |
| `--compositor` cannot find the compositor endpoint | You are not in a login running the patched compositor. Install the matching package, run `codex-window-session-gnome enable` (or `-kde`) and log in again. See [compositor-login.md](compositor-login.md). |
| Compositor and visual modes refuse on X11 | They need a Wayland login. Agent commands and accessibility turns work on X11. |

## Undo everything

```sh
codex-window-session-gnome rollback   # only if you enabled a compositor package (or -kde)
linux-native-computer-use skills uninstall
linux-native-computer-use uninstall
npm uninstall -g linux-native-computer-use
```

Remove compositor packages with `sudo apt remove native-window-control-gnome` (or `-kde`) after rollback.
