# Fedora 42 compositor packages (experimental)

These files rebuild Fedora's own compositor source packages with this project's patches. They
then package the result in the same private-library layout as the Debian `.deb`s
(`integrations/package-compositor`). Builds run only in GitHub Actions
(`.github/workflows/compositor-fedora.yml`), inside digest-pinned `fedora:42` containers. The
matrix covers x86_64 (`ubuntu-24.04`) and aarch64 (`ubuntu-24.04-arm`) for GNOME and KDE. Never
build mutter or kwin on a desktop machine.

| Desktop | Fedora package rebuilt | Our patch | Runtime `Requires` (exact) |
|---|---|---|---|
| GNOME | `mutter-48.8-1.fc42.src.rpm` | `native/mutter-window-control/mutter-48.7.patch` applies unchanged, with zero fuzz | `gnome-shell = 48.8-1.fc42`, `mutter = 48.8-1.fc42` |
| KDE | `kwin-6.6.4-2.fc42.src.rpm` | `native/kwin-window-control-6.6.4/` (rebased compositor patch plus plugin port) | `kwin = 6.6.4-2.fc42`, `kwin-libs = 6.6.4-2.fc42` |
| GTK (check only) | `gtk4-4.18.6-1.fc42.src.rpm` | `native/gtk-window-identity/gtk-4.18.6.patch` applies unchanged | not packaged, as on Debian |

These are the final Fedora 42 updates. Fedora 42 is end of life, so its repositories are frozen
on `archives.fedoraproject.org`. The workflow points dnf at those archived repositories over
HTTPS, with Fedora's GPG checks on. Every SRPM is checked against the sha256 in
[`fedora-42.json`](fedora-42.json) before use. Before building, the build also confirms that the
repositories still serve exactly the pinned runtime versions.

## Files

- `fedora-42.json`: the pins (SRPM names and sha256 values, our patches, exact runtime versions).
- `fedora_compositor.py`: pure, unit-tested logic (`tests/unit/test_fedora_packaging.py`).
- `build-compositor`: the container entry point. `check-patches` runs `rpmbuild -bp` on all three
  SRPMs with our patches added (a fast gate). `gnome` and `kde` run `dnf builddep`, then
  `rpmbuild -bi` of the patched Fedora spec. They then stage the private files and build the
  binary RPM from `native-window-control.spec`.
- `native-window-control.spec`: the binary package template. It hides the private
  `libmutter`/`libkwin` from RPM's automatic `Provides`.

## Package layout

| Path | Content |
|---|---|
| `/usr/lib64/native-window-control/gnome/` | `libmutter-16.so.0`, `typelib/WindowTrial-1.0.typelib` |
| `/usr/lib64/native-window-control/kde/` | `libkwin.so.6`, `plugins/kwin/plugins/windowcontroltrial.so`, `bin/kwin_wayland` |
| `/usr/share/native-window-control/<desktop>/window-control.conf` | systemd user drop-in that `codex-window-session-<desktop> enable` installs |
| `/usr/bin/codex-window-session-<desktop>` | `integrations/window-control-session` |
| `/usr/share/gnome-shell/extensions/window-trial@native-desktop-control/` | GNOME picker |
| `/usr/share/doc/native-window-control-<desktop>/` | patches, plugin source, `compositor-login.md` |

The drop-in sits outside `%doc` because RPM installs can skip documentation
(`tsflags=nodocs`). The session helper looks in the Debian docs path first and then here.

KDE note: Fedora installs `/usr/bin/kwin_wayland` with `cap_sys_nice`. The dynamic loader then
ignores `LD_LIBRARY_PATH`, so the private `libkwin` would never load. The package therefore ships
its own patched `kwin_wayland`, without file capabilities. The drop-in puts its directory first
on `PATH`, and `kwin_wayland_wrapper` starts it from there. This copy does not get real-time
scheduling.

## Workflow outputs

Each matrix job uploads one artifact, `compositor-fedora-42-<desktop>-<arch>`, which holds:

- `native-window-control-<desktop>-0.1-0.experimental2.fc42.<arch>.rpm` (no `~`, so GitHub keeps
  the asset name unchanged)
- the exact Fedora SRPM used, which is the same file for both architectures
- `native-window-control-<desktop>-0.1-0.experimental2.fc42-sources.tar.gz`: a reproducible
  archive of our patches, plugin source, session helper and this packaging. It should be the
  same for both architectures. The integrator must check that the sha256 values match before
  uploading one copy.
- `fragment-fedora-42-<desktop>-<amd64|arm64>.json`: a manifest entry with `"tag":
  "compositor-vPENDING"` and `"status": "experimental"`, in the shared compositor-manifest
  format.

The integrator uploads the RPMs and source files to a `compositor-v<N>` GitHub Release. They
then replace `compositor-vPENDING` with that tag and merge the fragments into
`integrations/release/compositor-manifest.json`. The workflow never creates releases.

## Status

Experimental. The CI build shows that the patches apply and compile against Fedora's sources. No
real Fedora 42 GNOME or Plasma login has been tested.
