# Upstream proposals: per-window agent control on stock GNOME and KDE

This directory holds the material needed to propose, to the GNOME, KDE and
freedesktop.org projects, the compositor support that this project currently
ships as private patches. Nothing here has been submitted. The maintainer
submits it under their own account; the exact steps are at the end.

| File | Purpose |
| --- | --- |
| [window-control-portal.md](window-control-portal.md) | Desktop-neutral design: an `org.freedesktop.portal.WindowControl` interface and its backend and compositor contract |
| [mr-mutter.md](mr-mutter.md) | Draft merge-request text for gitlab.gnome.org/GNOME/mutter |
| [mr-kwin.md](mr-kwin.md) | Draft merge-request text for invent.kde.org/plasma/kwin |
| [mr-xdg-desktop-portal.md](mr-xdg-desktop-portal.md) | Draft pull-request text for github.com/flatpak/xdg-desktop-portal |
| [patches/](patches/README.md) | Our Mutter 48.7 and KWin 6.3.6 changes as reviewable `git format-patch` series, plus the result of replaying them on current upstream |

## The problem

An AI agent (or any assistive automation) should be able to operate **one
window the user chose** while the user keeps working in another window of
the same desktop: read its pixels, click, scroll, drag and type into it,
without moving the user's pointer, stealing keyboard focus, raising the
window or reaching the clipboard. The user must be able to see that control
is active and stop it at any time, and touching the controlled application
must hand it straight back to the user.

On X11 this was approximated (unsafely) with XTEST or `XSendEvent`; on
Windows with window messages and UI Automation; on macOS with the
Accessibility API and per-process event posting. Wayland deliberately gives
clients no way to inject input into, or read the pixels of, another client.
That is the right default, and it means this feature can only be provided
by the compositor, behind a consent flow the compositor or its portal
backend owns.

## Why the existing interfaces are not enough

| Interface | What it gives | Why it does not solve this |
| --- | --- | --- |
| `org.freedesktop.portal.ScreenCast` (source type `WINDOW`) | A PipeWire stream of one chosen window | Pixels only. No input, no accessibility identity. |
| `org.freedesktop.portal.RemoteDesktop` + libei (`ConnectToEIS`) | Virtual pointer, keyboard and touch devices; absolute motion can be mapped to a ScreenCast stream through `mapping_id` | The devices belong to the desktop seat. Keys go to whatever has keyboard focus, so typing into a background window means taking focus from the user. Mutter 48.7 creates its EIS devices on the default seat and delivers keys to the focused surface; KWin 6.3.6 feeds EIS keys into its normal keyboard path, whose focus follows the active window ([evidence](../window-scope.md#input-routing-for-already-open-wayland-applications)). |
| `org.freedesktop.portal.InputCapture` | Physical input redirected *to* the capturing app | The opposite direction (input sharing such as barriers/KVM). |
| `org.freedesktop.portal.Clipboard` | Clipboard access for a RemoteDesktop session | Desktop-wide clipboard, which a window-scoped grant must specifically withhold. |
| wlroots `virtual-keyboard`/`virtual-pointer`, KDE `fake_input` | Privileged clients inject seat input | Seat-global and focus-following, same limitation as libei; also not portal-mediated. |
| `ext-foreign-toplevel-list-v1` + `ext-image-capture-source-v1` / `ext-image-copy-capture-v1` | Identify and capture a specific toplevel | Pixels only, and not exposed to ordinary clients on the tested GNOME and KDE builds. |
| AT-SPI | Semantic actions on accessible objects | Works in the background for well-behaved toolkits, but canvas, custom-drawn and many Electron widgets need visual input, and nothing ties an AT-SPI root to a window the user picked. |

The missing primitive is a **window-scoped input context**: keyboard and
pointer state that belongs to one granted toplevel, delivered to the
application through the wl_keyboard/wl_pointer objects it already has,
while the physical seat keeps its own focus, pressed keys, grabs and
clipboard. Only the compositor can create that, because it owns seat focus,
serials and selection delivery.

## What our patches do

Both compositors were changed along the same lines. Details and file-level
pointers are in the [patch series](patches/README.md); measured behaviour is
in the [release qualification](../release-qualification.md) and
[compositor trial report](../compositor-trial.md).

1. **A logical seat per controlled client, never advertised.** Mutter
   creates two extra `MetaWaylandSeat`s without a `wl_seat` global. KWin
   creates an unadvertised `SeatInterface` per client connection. Clients
   still see exactly one `wl_seat`.
2. **Reuse the client's existing devices.** When a grant starts routing, the
   client's already-bound `wl_keyboard` and `wl_pointer` resources (and, in
   Mutter, relative-pointer and gesture resources) are re-homed onto the
   logical seat with their protocol IDs unchanged. This matters: Electron
   37 binds only its first seat, so the earlier "announce a second seat"
   approach failed for it ([evidence](../background-input-design.md)).
3. **Deliver input only to the granted surface.** Pointer events are
   window-local, checked against the surface input region (for a drag, the
   whole swept rectangle). Keyboard focus on the logical seat is set only to
   the granted surface. Text uses the logical seat's current keymap for
   printable ASCII (Mutter) or a private US keymap on the logical seat
   (KWin, restored to the desktop keymap on release), a fixed
   allow-list of 15 editing chords, and a bounded Unicode path that sends
   short-lived per-client keymaps and then restores the original.
4. **The human always wins.** If the physical seat gives pointer focus,
   keyboard focus or a touch point to any surface of the controlled client,
   the grant is released before that event is delivered. Input is refused
   while the physical pointer is over, or holding an implicit grab on, that
   client, or while that client owns the focused window.
5. **Contain authority.** While a client is controlled, selection reads
   (`wl_data_offer`, primary selection, and in KWin wlr data-control) are
   refused, `xdg_activation_v1` cannot activate, and serial-based requests
   (move, resize, window menu, popup grabs; in KWin also set_selection) are
   refused. KWin additionally keeps rejecting serials issued before the
   release, and refuses to grant clients that hold data-control, fake-input
   or Plasma window-management objects.
6. **Consent, indicator and revocation in trusted UI.** A GNOME Shell
   extension (Mutter) or the KWin plugin shows a picker naming the
   requesting process ID, with live thumbnails when titles collide, and a
   persistent Stop control (a panel indicator on GNOME, an always-on-top
   button on KDE). Grants end on Stop, window close or unmap, screen lock,
   requester disconnect and user takeover. One grant per requester and per
   client connection; GNOME allows two concurrent grants.
7. **Bind the accessibility tree to the same choice.** The client publishes
   its AT-SPI bus name and root path on its own surface with
   `gtk_surface1.set_a11y_properties` (gtk-shell v7). The picker verifies
   the bus peer's PID against the Wayland client's PID before using it.
   Upstream GTK 4.24 sends this request and upstream Mutter 50 already
   implements it; the KWin plugin implements gtk-shell because KWin has no
   gtk-shell support.
8. **Frame tokens.** Every click, scroll and drag must quote the token of the
   latest capture; the controller re-captures and refuses if the pixels
   changed, so the agent never acts on stale coordinates.

All of this is opt-in (environment variable plus, on KDE, a disabled-by-
default plugin) and is shipped only as experimental Debian 13 packages.
There has been no independent security review.

## Security model

The proposal keeps every decision with the desktop:

- **Who may ask**: any local process may *request* a session (as with
  ScreenCast today); sandboxed apps go through the portal and are identified
  by app ID, unsandboxed ones by PID. A request alone grants nothing.
- **What the user grants**: one live toplevel, chosen in compositor-owned
  UI, with separately listed capabilities (pixels, pointer, keyboard,
  accessibility). Replacing or reopening the window needs a new grant.
- **What the controller can reach**: only that surface. It cannot pick
  coordinates outside it, cannot move the user's focus or pointer, cannot
  read or set the clipboard, cannot activate other windows, and cannot use
  injected serials to start grabs or moves.
- **Visibility and revocation**: an always-visible indicator while any grant
  is active; Stop, lock, window destruction, requester exit and user
  takeover all revoke. After revocation no further frames or events are
  delivered; events already delivered cannot be recalled.
- **Known limits**: a granted application can still do anything its own UI
  allows (save, send, delete). Two windows of one client connection cannot
  be controlled independently, because toolkits keep one keyboard focus per
  connection. Modal dialogs, subsurfaces, XWayland, scaling and IME
  composition are refused or untested.

## Relation to libei and the portals

The proposal does not replace libei or RemoteDesktop. It adds a session
type whose devices are *bound to a window*:

- capture reuses the ScreenCast window stream (PipeWire);
- input can be carried by libei, with the compositor creating the EIS
  devices on the window's logical seat instead of the desktop seat, and
  exposing a single region in window-local coordinates;
- the session object, restore tokens and `Closed` signal follow the existing
  `org.freedesktop.portal.Session` conventions;
- clipboard stays unavailable to these sessions.

See the [design proposal](window-control-portal.md) for the API.

## Prior art

- **Windows**: posting messages to an `HWND` and UI Automation patterns act
  on a window without foreground focus but are unreliable for many
  toolkits; Power Automate's picture-in-picture mode instead runs automation
  in a separate child session ([docs](https://learn.microsoft.com/en-us/power-automate/desktop-flows/run-desktop-flows-pip)).
- **macOS**: the Accessibility API (`AXUIElement`) acts on background apps,
  and Quartz can post events to a specific process; access is gated by
  per-app Accessibility/Screen Recording permissions in System Settings.
- **X11**: `XSendEvent` marks events as synthetic and many toolkits ignore
  them; XTEST is global and focus-following.
- **Wayland**: the ext image-capture protocols identify and capture a
  toplevel; libei and the RemoteDesktop portal standardise consented
  virtual input at seat level; Newton explores per-surface accessibility
  trees sent with Wayland commits
  ([update](https://blogs.gnome.org/a11y/2024/06/18/update-on-newton-the-wayland-native-accessibility-project/)).
- **Upstream already has part of this**: GTK 4.24 publishes its AT-SPI root
  on gtk-shell v7 and Mutter 50 stores it as the `a11y-dbus-name` and
  `a11y-object-path` properties of `MetaWindow` (mutter commit 6ac844dbc,
  MR !4542).

## Regenerating the patch series

```sh
integrations/upstream/regenerate-patches            # writes docs/upstream/patches/
integrations/upstream/regenerate-patches --rebase   # also replays onto upstream main/master
```

The script clones Mutter and KWin blob-less into `build/upstream/`, checks
that the tags we patch (48.7 and v6.3.6) still name the pinned commits
(`f4abb824f…`, `b8de432944…`; it stops if a tag moved), checks those out, splits
`native/mutter-window-control/mutter-48.7.patch` and
`native/kwin-window-control/kwin-6.3.6.patch` into the commits described by
`integrations/upstream/{mutter,kwin}-series.json` using
`integrations/upstream/split_series.py`, checks that each series adds up to
exactly the pinned patch, imports the KWin plugin as a final commit, and
writes the patches with fixed dates so the output is byte-stable. It never
compiles anything and never contacts a forge beyond `git clone`/`fetch`.

## Submission steps (for the maintainer)

Nothing has been posted. To submit under your own accounts:

1. **Decide licensing and attribution.** The series modifies GPL-2.0-or-later
   files in Mutter and KWin (KWin's `src/wayland` files are LGPL-2.1-only
   OR LGPL-3.0-only OR LicenseRef-KDE-Accepted-LGPL). Confirm you can and do
   contribute these changes under each file's existing license (this
   project's own code is GPL-3.0-or-later). Add an SPDX header to the KWin
   plugin's `control.cpp`, which has none. Each commit carries a
   `Co-Authored-By: Claude` trailer; check each project's current policy on
   AI-assisted contributions and keep or adjust the disclosure accordingly.
2. **Open design discussions first** (recommended by both projects for new
   protocol-level features):
   - xdg-desktop-portal: open a GitHub *discussion or issue* at
     https://github.com/flatpak/xdg-desktop-portal using the text of
     [mr-xdg-desktop-portal.md](mr-xdg-desktop-portal.md) and link the design doc.
   - GNOME: open an issue at https://gitlab.gnome.org/GNOME/mutter/-/issues
     with the motivation and security sections of [mr-mutter.md](mr-mutter.md).
   - KDE: open a thread on https://discuss.kde.org (Plasma development) or
     the kwin Matrix room, then an issue/MR on invent.kde.org.
3. **Regenerate with your submission identity**:
   ```sh
   UPSTREAM_AUTHOR_NAME="Your Name" UPSTREAM_AUTHOR_EMAIL="you@example.org" \
     integrations/upstream/regenerate-patches --rebase
   ```
4. **Mutter** (draft MR, RFC):
   ```sh
   cd build/upstream/mutter
   # Fork GNOME/mutter on gitlab.gnome.org, then:
   git remote add fork git@ssh.gitlab.gnome.org:<you>/mutter.git
   git checkout -b wip/window-control window-control-48.7
   git rebase origin/main            # resolve the conflicts listed in patches/README.md;
                                     # drop commit 1 (already upstream as 6ac844dbc)
   meson setup _build && meson compile -C _build && meson test -C _build   # on a machine with enough RAM, or rely on the MR CI
   git push fork wip/window-control
   ```
   Open a **Draft** MR against `main`, paste [mr-mutter.md](mr-mutter.md),
   and link the GNOME issue. A GNOME Shell MR for the picker/indicator would
   follow once the Mutter API shape is agreed.
5. **KWin** (draft MR, RFC):
   ```sh
   cd build/upstream/kwin
   # Fork plasma/kwin on invent.kde.org, then:
   git remote add fork git@invent.kde.org:<you>/kwin.git
   git checkout -b work/window-control window-control-6.3.6
   git rebase origin/master          # see patches/README.md for the expected conflicts
   cmake -B build -DKWIN_BUILD_WINDOW_CONTROL=ON && cmake --build build && ctest --test-dir build
   git push fork work/window-control
   ```
   Open a **Draft** MR against `master` and paste [mr-kwin.md](mr-kwin.md).
6. **xdg-desktop-portal**: once the discussion converges, add
   `data/org.freedesktop.portal.WindowControl.xml`,
   `data/org.freedesktop.impl.portal.WindowControl.xml`, the frontend in
   `src/`, documentation and tests, following the existing
   ScreenCast/RemoteDesktop code, and open a PR with
   [mr-xdg-desktop-portal.md](mr-xdg-desktop-portal.md). Backends
   (xdg-desktop-portal-gnome, xdg-desktop-portal-kde) follow separately.
7. Keep the experimental packages of this project on the private patches
   until an upstream interface is released; then switch the host to the
   portal and retire `native/`.
