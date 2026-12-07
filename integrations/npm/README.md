# Linux Native Computer Use

Give Codex access to one window you choose while you type in another. This kit targets Debian 13 on x86-64. It includes the local **Computer (Wayland)** Codex plugin, its native host, matched compositor packages and corresponding sources. Install the Codex desktop app separately.

## Install

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup
```

The npm package has no install scripts. The setup command checks the bundled files and installs the host under `~/.local`. Add `~/.local/bin` to your PATH if needed. GTK, PyGObject and the system desktop dependencies must be installed separately.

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
