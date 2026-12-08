# Linux Native Computer Use kit

This kit installs a window-scoped Codex host and a local Codex plugin. The optional version-matched GNOME or KDE compositor packages (Debian 13 amd64, experimental2) are assets of the project's `compositor-vN` GitHub Releases; `linux-native-computer-use compositor` downloads them and verifies them against `compositor-manifest.json` in this kit. It uses a separately installed Codex desktop application. The separate preview profile can require its own sign-in. The plugin starts a dedicated Codex turn for the window you select. The stock Linux Computer Use provider is still a separate integration.

## Install the host

Extract the archive into a directory you intend to keep. From the extracted directory run the following as your normal user.

```sh
sha256sum --check --quiet SHA256SUMS
./install-host
~/.local/bin/codex-window --help
```

The installer takes an optional absolute user prefix. It installs the Python host, the per-window Sky adapter, and the pinned Vercel accessibility executable locally. On x86_64 it uses the archive in `vendor/`; on aarch64 it downloads the upstream agent-desktop 1.4.0 aarch64 archive and verifies its pinned SHA-256. Make the prefix's bin directory available on PATH in the Codex process. On x86_64 the user-space installation reads only the kit and installed system dependencies. Each signed-in model turn needs its usual API connection. The host expects Debian's Python 3 with PyGObject, GTK 4, AT-SPI and GdkPixbuf introspection. See the Debian package metadata for the exact compositor dependencies.

## Try the second GNOME desktop without logging out

The nested launcher opens a window on your current desktop. It requires the matching GNOME Shell and Mutter packages, a working X11 or XWayland DISPLAY, Xephyr (Debian package `xserver-xephyr`), xauth, bubblewrap with working user namespaces, dbus-daemon, libglib2.0-bin, PipeWire, WirePlumber and FFmpeg with libx264. This path extracts the experimental Debian package as your normal user. `linux-native-computer-use preview` does all of this; by hand:

```sh
linux-native-computer-use compositor download --desktop gnome   # prints the verified path
dpkg-deb -x ~/.cache/native-linux-computer-use/compositor/compositor-v1/native-window-control-gnome_0.1~experimental2_amd64.deb ./gnome-package
project/integrations/nested-gnome start --package-root "$PWD/gnome-package"
```

Leave that terminal running. The launcher prints a session directory and a ready message. In a second terminal, set `lab` to the printed directory and substitute it for the example below. Use two independent Wayland apps inside that desktop. For example, with Calculator and Zenity installed:

```sh
lab=/tmp/codex-window-lab.EXAMPLE
nested="$PWD/project/integrations/nested-gnome"
"$nested" run "$lab" gnome-calculator &
"$nested" run "$lab" zenity --text-info --editable --title="My notes" </dev/null &
"$nested" run "$lab" "$PWD/project/integrations/launch-codex-wayland" &
```

The Codex launcher checks the compositor endpoint, installs the project plugin into a separate Codex profile and starts a separate Electron instance. Pass `--app /absolute/path/to/copy/ChatGPT` to launch an existing private copy that has its accompanying `resources/codex`. Pass `--profile /absolute/profile-directory` to choose where that instance keeps its app data and sign-in. Finish signing in before starting the recorder.

Inside the nested desktop, open Activities and search for **Record window test**. Launch it, then select the target through the Codex plugin and type in the other app. To finish, search for and launch **Stop window recording**. The video is saved in your Videos directory as `Codex window test SESSION.mp4`, where SESSION is the suffix of the printed session directory. Later recordings receive a numbered filename. You can also start the terminal recorder with an explicit output path:

```sh
"$nested" record "$lab" "$PWD/window-selection.mp4"
```

The recorder captures only the nested desktop at 15 frames per second with no audio. In that desktop, invoke the local project plugin from Codex and request a calculation. Pick the already-open Calculator in the compositor chooser, move the pointer to My notes, focus it, and type while the calculation runs. Ctrl+C in the recording terminal finalizes the MP4, or recording ends after three minutes. Closing the Xephyr window ends the isolated GNOME session.

## Enable a compositor in a regular login

In a matching Debian 13 installation, choose **one** desktop package. `compositor install` downloads and verifies it, refuses when the installed compositor revision differs from the one the package pins, and prints the `sudo apt-get install` command instead of escalating itself.

```sh
# GNOME Shell 48.7 and Debian Mutter 48.7
linux-native-computer-use compositor install --desktop gnome
codex-window-session-gnome enable
codex-window-session-gnome status

# KDE KWin 6.3.6
linux-native-computer-use compositor install --desktop kde
codex-window-session-kde enable
codex-window-session-kde status
```

Enablement takes effect in a new Wayland login. The host installer alone makes no changes to the compositor or desktop settings. In an already configured second session, you can use the host there immediately. To undo enablement, run the matching session helper with `rollback` before removing the package, then start a new login when convenient.

## Enable the local Computer plugin

Use the configuration profile for the Codex instance that will run the task. The commands below use the executable bundled with the Debian desktop app. If you set a separate CODEX_HOME for that instance, use it for both commands. Keep the extracted directory at the registered path.

```sh
/usr/lib/chatgpt/resources/codex plugin marketplace add "$PWD/project/integrations/codex-marketplace"
/usr/lib/chatgpt/resources/codex plugin add computer@native-wayland
```

Open a new chat in the opted-in desktop session and select the local **Computer (Wayland)** plugin if available. Direct invocation is `codex-window --compositor --prompt "Read the heading in the selected window."` The compositor requests consent for one already-open native Wayland window. After selecting it, focus a different application and keep the pointer there while the agent works. The panel Stop action or `codex-window stop SESSION_ID` ends access.

## Contents and sources

`compositor-manifest.json` pins each compositor package and its corresponding sources by SHA-256. They are published together in the same `compositor-vN` GitHub Release: the Debian packages, the Debian source descriptors, upstream archives and Debian patch archives matching the compositor versions, and `native-window-control-project-source_*.tar` with the project sources the packages were built from. `linux-native-computer-use compositor download --sources` saves them under their Debian names in `~/.cache/native-linux-computer-use/compositor/compositor-v1/`. `project/native/` holds this project's changes, desktop picker, GTK identity patch and KWin plugin sources. `project/integrations/` holds the host installer, local plugin and Debian packager. `vendor/` holds the pinned Vercel 1.4.0 Linux release, and its license is in `project/integrations/licenses/`. To reconstruct the compositor sources:

```sh
linux-native-computer-use compositor download --desktop gnome --sources
linux-native-computer-use compositor download --desktop kde --sources
source=~/.cache/native-linux-computer-use/compositor/compositor-v1
dpkg-source -x "$source/mutter_48.7-0+deb13u1.dsc" mutter-source
patch -d mutter-source -p1 < project/native/mutter-window-control/mutter-48.7.patch
dpkg-source -x "$source/kwin_6.3.6-1+deb13u1.dsc" kwin-source
patch -d kwin-source -p1 < project/native/kwin-window-control/kwin-6.3.6.patch
```

Build dependencies and the Codex desktop binary are supplied separately. See project/docs/release-qualification.md for tested operations and limitations, project/docs/compositor-trial.md for build guidance, and project/native/kwin-window-control/README.md for KWin plugin build instructions. The checksums detect changed files. This is a locally assembled, unsigned experimental candidate.

## License and inventory

Original project code is GPL-3.0-or-later. Read `project/LICENSE` and `project/THIRD_PARTY.md` for license scope and upstream notices. The CycloneDX inventory in `bom.cdx.json` records hashes for the archives in this kit. Each compositor release has its own `bom.cdx.json` and `SHA256SUMS`.
