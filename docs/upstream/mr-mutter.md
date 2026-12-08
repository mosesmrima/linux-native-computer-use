# Draft MR: Mutter — window-scoped input contexts for consented per-window control

Target: https://gitlab.gnome.org/GNOME/mutter, branch `main`. Post as a
**Draft / RFC**. Series: [patches/mutter](patches/mutter/) (against 48.7;
see [patches/README.md](patches/README.md) for the rebase status).

---

**Title:** RFC: wayland: Window-scoped input contexts for consented per-window control

## Motivation

Assistive automation and AI agents increasingly need to operate a single
application window *alongside* the user: read its pixels, click and type
into it, while the user keeps working elsewhere on the same desktop.
Today the only consented input path on GNOME is the RemoteDesktop portal
with libei, whose devices live on the default seat: keys go to the focused
surface, so operating a background window means stealing the user's focus.

This series prototypes the missing compositor primitive: a hidden,
per-client input context bound to one toplevel the user picked, delivered
through the client's existing `wl_keyboard`/`wl_pointer` objects, while the
physical seat keeps its own focus, pressed keys, grabs and clipboard. It
ships in an experimental Debian 13 build (Mutter 48.7) and was qualified
with GTK 4, VS Code and Electron 37 applications, including two
concurrent controllers while a scripted foreground driver typed into a
third application (19/19 foreground characters delivered in that run).

We are posting it to discuss the approach, not for merge as is. The
consent UI lives in GNOME Shell (a picker and a panel indicator, currently
an extension) and should eventually be driven by a portal; a design for a
desktop-neutral `org.freedesktop.portal.WindowControl` is linked below.

## What the series does

1. `wayland/gtk-shell: Add gtk_surface1.set_a11y_properties (version 7)` —
   **already upstream** in a different form (6ac844dbc, !4542, Mutter 50).
   Kept only so the series applies to 48.7; it will be dropped on rebase.
   One difference worth discussing: our version validates the tuple
   (unique bus name, non-root object path, length bounds) before storing it.
2. `wayland: Add helpers to move one client's devices between seats` —
   re-home a client's `wl_keyboard`, `wl_pointer`, relative-pointer and
   gesture resources to another `MetaWaylandSeat` without changing IDs.
3. `wayland/seat: Add unadvertised per-window grant seats` — when enabled,
   create two extra seats that are never `wl_seat` globals; a grant ties one
   to exactly one `wl_client` and one toplevel.
4. `wayland/seat: End a window grant when the user interacts with its client`
   — the physical seat focusing, entering or touching the controlled client
   releases the grant before the human event is delivered.
5. `wayland: Withhold selections, activation and grabs from a granted client`
   — no clipboard/primary reads, no `xdg_activation`, and
   `meta_wayland_seat_get_grab_info()` refuses the client (no moves,
   resizes, popup grabs or window menus from injected serials).
6. `wayland/keyboard: Add bounded text and key-chord synthesis for grant keyboards`
   — printable ASCII via the current keymap (Shift/level-3 only), a fixed
   allow-list of 15 editing chords, and a bounded Unicode path using
   temporary per-client keymaps; never on the physical seat.
7. `wayland: Add window-control entry points for capture and input` — the
   in-process API used by the Shell picker (`meta_trial_*`): begin/stop,
   window-only capture (≤ 4 MP, no subsurfaces), click/drag/scroll with
   input-region checks, type/key/unicode.

## API

The prototype exports `meta_trial_*` functions consumed through a GIR by a
GNOME Shell extension that owns the D-Bus surface. For upstream we propose:

- Mutter: a private `MetaWindowControl` object (or extension of the
  existing remote-desktop session code) that creates a grant for a
  `MetaWindow`, attaches EIS devices to the grant seat, and emits `ended`
  with a reason (stop, user-input, unmanaged, lock, requester-gone).
- GNOME Shell: picker and indicator, as for screen sharing today.
- xdg-desktop-portal-gnome: implement `org.freedesktop.impl.portal.WindowControl`
  on top of `org.gnome.Mutter.RemoteDesktop`/`ScreenCast` extensions.

Input would then arrive through libei rather than bespoke D-Bus methods,
and capture through the existing `RecordWindow` screencast path.

## Security

- Opt-in (currently `NATIVE_WINDOW_CONTROL=1`); no behaviour change while no
  grant exists — the grant seats are not created unless enabled.
- Grant seats are never advertised; only the compositor can route to them.
- Only the picked surface receives events; coordinates are window-local and
  checked against the input region.
- Input is refused while the physical pointer is over or grabbing the
  controlled client, during touch sequences, or while it owns the focused
  window. User interaction releases the grant first.
- Clipboard, primary selection, activation and serial-based grabs are
  withheld from the controlled client.
- The Shell side shows the requester's PID, live thumbnails for duplicate
  titles, a persistent indicator with Stop, and revokes on lock/greeter,
  window unmanage and requester disconnect. Two concurrent grants maximum.
- Not addressed: effects inside the application itself; XWayland; scaled or
  transformed surfaces; subsurfaces and modal dialogs (refused); IME
  composition. No independent security review has been done.

## Test plan

- [ ] Existing `meson test` suites pass with the feature disabled and
      enabled (no grant).
- [ ] New wayland test clients (`src/tests/wayland-test-clients`):
      grant a toplevel, verify `wl_pointer.button`/`wl_keyboard.key`
      arrive on the granted surface only, while a second client keeps
      keyboard focus and receives physical events.
- [ ] Takeover: physical pointer enter / focus change / touch on the
      controlled client ends the grant before delivering the event once.
- [ ] Containment: `wl_data_offer.receive`, primary selection,
      `xdg_activation_v1.activate`, `xdg_toplevel.move/resize`,
      `xdg_popup.grab` are refused during a grant.
- [ ] Keymap: after a Unicode sequence the client's original keymap is
      restored and an ASCII key produces the expected keysym.
- [ ] Lifetime: surface destroy, compositor shutdown, two concurrent grants,
      refusal of a second grant on the same client.
- [ ] Manual: GTK 4 and Electron applications edited in the background while
      typing into another app (reproduced from our qualification runs).

## Open questions

1. Is a hidden per-client `MetaWaylandSeat` the right abstraction, or should
   this be a lighter "input context" inside `MetaWaylandKeyboard`/`Pointer`?
2. End vs. pause on user takeover?
3. Should the grant attach libei devices (preferred), or keep a private
   D-Bus API between Shell and Mutter?
4. Text beyond the keymap: temporary per-client keymaps (as here),
   input-method, or a libei extension?
5. Should `gtk_surface1.set_a11y_properties` values be validated as in
   commit 1 before being exposed as `MetaWindow` properties?

Links: design proposal (`docs/upstream/window-control-portal.md` in
github.com/mosesmrima/linux-native-computer-use), qualification and
recordings (`docs/release-qualification.md`).
