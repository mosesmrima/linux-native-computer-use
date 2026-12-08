# Run window control in a Debian Wayland login

The qualified packages target Debian 13 amd64, GNOME Shell 48.7 with Mutter 48.7, and KWin 6.3.6. Experimental builds for Debian 13 arm64 and Ubuntu 25.04 (amd64, arm64) are listed in the [build table](#build-and-qualify-the-packages). Their dependencies pin the tested distro package revisions. Each package installs the patched compositor library in a private directory. Activation is per user. Each agent must still obtain its own approval from the desktop picker.

## Install and opt in

Install the package for your desktop and the user command from the checkout.

```sh
# GNOME
sudo apt install ./dist/native-window-control-gnome_0.1~experimental2_amd64.deb
codex-window-session-gnome enable
codex-window-session-gnome status

# KDE Plasma
sudo apt install ./dist/native-window-control-kde_0.1~experimental2_amd64.deb
codex-window-session-kde enable
codex-window-session-kde status
```

```sh
make install-window
```

Save your work and start a new Wayland login on the chosen desktop. The helper configures the compositor service and the desktop picker for the next login. An app already open in that login can be selected later. The command below starts a signed-in Codex turn and opens the native chooser.

```sh
codex-window --compositor --prompt "Read the open document and verify its heading."
```

Choose the target and then work in another app. Use the desktop Stop control for that grant or the exact command printed by the host, `codex-window stop SESSION_ID`. The picker authorizes capture and supported input for the selected Wayland window. App-defined actions can have normal effects on the application's files and state.

## Use the bundled Linux Sky SDK

The portable host bundle includes `sky-window` next to `codex-window`. Set the native Linux executable for a Sky SDK client that supports this option. The executable opens its own window picker and uses the scoped backend.

```sh
export OAI_SKY_LINUX_BIN="$(dirname "$(readlink -f "$(command -v codex-window)")")/sky-window"
```

This was tested with the installed JavaScript SDK. The stock desktop chat has a separate provider registration path.

## Roll back

Run the matching command in a terminal or from a text console logged in as the same user. It restores the saved picker and service settings. Start a new Wayland login to load the distro compositor again. Keep the package installed until rollback has completed.

```sh
codex-window-session-gnome rollback
# On KDE use codex-window-session-kde rollback
```

If a managed file has changed independently, the helper reports its path so you can reconcile that edit. A distribution update that changes the compositor ABI requires a matching build.

## Build and qualify the packages

Each package comes from a recipe in `integrations/release/compositor-builds.json`: the distro, release and desktop, the exact distro source version and its pinned sha256 sums, our patch for that upstream version, and the exact distro package versions the package `Depends` on. Ports for other upstream versions live beside the Debian 13 patches, for example `native/mutter-window-control/mutter-48.1.patch` and `native/kwin-window-control/kwin-6.3.4.patch` for Ubuntu 25.04. The pinned Debian 13 patch files never change.

| Recipe | Mutter / GNOME Shell | KWin | Patch | Status |
|---|---|---|---|---|
| Debian 13 amd64 | 48.7-0+deb13u1 / 48.7-0+deb13u2 | 4:6.3.6-1+deb13u1 | mutter-48.7, kwin-6.3.6 | qualified |
| Debian 13 arm64 | same | same | same | experimental |
| Ubuntu 25.04 amd64, arm64 | 48.1-1ubuntu3.1 / 48.0-1ubuntu1.3 | 4:6.3.4-0ubuntu2 | mutter-48.1, kwin-6.3.4 | experimental |

The `Compositor packages` workflow (`.github/workflows/compositor-debs.yml`) builds every recipe for amd64 and arm64 in a clean `debian:trixie` or `ubuntu:25.04` container. `integrations/build-compositor-deb` downloads the exact source with `apt-get source`, checks it against the pinned sums, applies the patch with zero fuzz, configures with the distro's own `debian/rules`, builds only the compositor library (plus the typelib or the KWin plugin), checks that the patched library still exports every symbol of the distro library, and runs `integrations/package-compositor`. It uploads the package, the exact source files and a manifest fragment as workflow artifacts; the `fragment` job merges them into `compositor-fragment.json` and drops rebuilds of builds that `compositor-manifest.json` already lists, because those have the same file name but different bytes and must never replace a published asset. The workflow never publishes. GitHub serves a `~` in a release asset name as `.`, so CI uploads each package under that name (for example `native-window-control-gnome_0.1.experimental2_arm64.deb`) and the manifest lists it that way; the Debian package version inside is unchanged. Each package also carries its build scripts and recipes under `/usr/share/doc/<package>/build-source/`. Never run the build script on a desktop: it installs build dependencies and overwrites container-local headers.

`integrations/package-compositor gnome|kde` picks the recipe for the host (override with `--distro`, `--release`, `--arch` and `--multiarch`) and reads staged libraries from `build/routed-mutter`, `build/mutter-trial` and `build/routed-kwin` (override with `--built` and `--typelib`). Use `--stock-copyright` when the matching distro copyright file is elsewhere. Outputs go to `dist/`. Each package carries `build.json` with its build id and exact requirements. `codex-window-session-* enable` refuses to activate unless every listed package is installed at exactly that version, and `status` reports the matching build. `linux-native-computer-use doctor` checks the installed versions against every build in `integrations/release/compositor-manifest.json`.

`tests/package_session_qualification.py` exercises dpkg install and purge, enable and rollback with a private systemd user manager, and fresh isolated compositor processes. It checks the actual mapped libraries and endpoint availability on each side of rollback. The nested Plasma startup test also runs Debian’s startplasma-wayland and checks its real desktop and panel layout. Physical display-manager login and other distro builds require separate qualification.
