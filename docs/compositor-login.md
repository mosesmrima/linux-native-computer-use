# Run window control in a Debian Wayland login

These packages target Debian 13 amd64, GNOME Shell 48.7 with Mutter 48.7, and KWin 6.3.6. Their dependencies pin the tested distro package revisions. Each package installs the patched compositor library in a private directory. Activation is per user. Each agent must still obtain its own approval from the desktop picker.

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

Stage the matching routed libraries under `build/routed-mutter` and `build/routed-kwin`, then run `integrations/package-compositor gnome` or `integrations/package-compositor kde`. Use `--stock-copyright` when the matching distro copyright file is in a private sysroot. Outputs go to `dist/`.

`tests/package_session_qualification.py` exercises dpkg install and purge, enable and rollback with a private systemd user manager, and fresh isolated compositor processes. It checks the actual mapped libraries and endpoint availability on each side of rollback. The nested Plasma startup test also runs Debian’s startplasma-wayland and checks its real desktop and panel layout. Physical display-manager login and other distro builds require separate qualification.

## Fedora 42 (experimental)

GitHub Actions builds experimental RPMs for Fedora 42 on x86_64 and aarch64, for GNOME
(`mutter`/`gnome-shell` `48.8-1.fc42`) and KDE (`kwin` `6.6.4-2.fc42`). The build is described in
[`packaging/fedora/README.md`](../packaging/fedora/README.md). Install the RPM published for your
desktop with `sudo dnf install ./native-window-control-<desktop>-0.1-0.experimental2.fc42.<arch>.rpm`.
Then use the same `codex-window-session-<desktop> enable`, `status` and `rollback` commands as
above. These builds are not yet tested on a real Fedora login.
