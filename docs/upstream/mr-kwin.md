# Draft MR: KWin — per-connection seat endpoints for consented per-window control

Target: https://invent.kde.org/plasma/kwin, branch `master`. Post as a
**Draft / RFC**. Series: [patches/kwin](patches/kwin/) (against v6.3.6;
see [patches/README.md](patches/README.md) for the rebase status).

---

**Title:** RFC: wayland: Per-connection seat endpoints for consented per-window control

## Motivation

AI agents and assistive automation need to operate one application window
next to the user: capture it, click, scroll and type into it, while the
user keeps working in another window. With the RemoteDesktop portal and
libei, KWin feeds injected keys into its normal keyboard path, whose focus
follows the active window, so background input means taking focus from
the user.

This series lets a trusted compositor component claim the input endpoint
of one client connection for one surface. The client keeps its existing
`wl_keyboard`/`wl_pointer` objects and sees one `wl_seat`; the physical
seat keeps its focus, keys and clipboard. It ships in an experimental
Debian 13 build (KWin 6.3.6) and was qualified with GTK 4, VS Code and
Electron 37, including two concurrent controllers while a scripted
foreground driver typed into a third application (66/66 foreground
characters delivered in that run).

We are posting it to discuss the approach. A desktop-neutral portal design
(`org.freedesktop.portal.WindowControl`) is linked below; on Plasma the
picker and indicator would move into xdg-desktop-portal-kde.

## What the series does

1. `wayland: Allow a SeatInterface without a wl_seat global` — an
   `advertise` flag on `SeatInterfacePrivate`.
2. `wayland: Give each client connection its own seat endpoint` —
   `SeatInterface::enableWindowInputRouting()` binds future clients'
   pointer/keyboard requests to an unadvertised per-connection
   `SeatInterface` that forwards to the physical seat until claimed.
   Clients that bound before enabling keep the old path.
3. `wayland: Let a trusted controller claim one client's endpoint for a window`
   — `claimWindowInput(surface)` / `releaseWindowInput()`; refused while
   the physical focus is on the client, during drags/touch, or for clients
   holding wlr data-control, fake-input or Plasma window-management.
4. `wayland: Release a window claim when the user interacts with its client`.
5. `wayland: Withhold selections, activation and serial-based requests from claimed clients`
   — data offers, primary selection and data-control receive/set, xdg
   activation, toplevel move/resize/window menu and popup grabs; serials
   issued before the release stay refused afterwards.
6. `plugins: Add an experimental window-control plugin` — verbatim import of
   our out-of-tree plugin (picker, Stop button, capture, input, gtk_shell1
   v7 for GTK window identity). Disabled by default
   (`KWIN_BUILD_WINDOW_CONTROL=OFF`, `EnabledByDefault: false`, plus an
   environment opt-in). This commit is for context; we expect it to be
   replaced by a portal backend.

## API

New on `KWin::SeatInterface` (patch 2–3):

```cpp
void enableWindowInputRouting();
SeatInterface *claimWindowInput(SurfaceInterface *surface); // returns the claimed endpoint
void releaseWindowInput();
static bool windowInputOwnsClient(wl_client *client);
static bool rejectsWindowInputSerial(wl_client *client, quint32 serial);
Q_SIGNAL void windowInputEnded();
```

For upstream we would rather attach EIS devices from the existing eis
plugin to a claimed endpoint, so input arrives through libei and the
RemoteDesktop/WindowControl portal, and drop the plugin's bespoke D-Bus
methods. Capture would reuse `screencast`'s window source.

## Security

- No behaviour change unless a component calls
  `enableWindowInputRouting()`; nothing does by default.
- Endpoints are unadvertised; clients cannot bind them.
- A claimed endpoint accepts focus only for the claimed surface.
- Physical focus, pointer entry or touch on the claimed client releases
  the claim first; the human event is delivered once, normally.
- Clipboard/primary/data-control transfers, activation and serial-based
  requests are refused for the claimed client, and stale serials stay
  invalid after release. Selection offers are withdrawn on claim.
- Clients with desktop-wide privileged protocols cannot be claimed.
- Plugin UI: picker titled with the requesting PID, thumbnails for
  duplicate titles, default Cancel, always-on-top Stop button; revocation
  on close/unmap/surface change, lock, caller disconnect.
- Not addressed: application-internal effects, XWayland, scaled or
  transformed roots, subsurfaces, modal dialogs (refused), IME. No
  independent security review has been done.

## Test plan

- [ ] Existing autotests pass; `autotests/integration` with routing enabled
      and no claim behaves identically.
- [ ] New integration test: two clients, claim one surface, verify keys and
      buttons reach only the claimed surface while the other client keeps
      focus and receives physical input.
- [ ] Takeover via pointer enter, keyboard focus and touch down.
- [ ] Containment: data offer receive, primary selection, data-control,
      xdg-activation, move/resize/show_window_menu, popup grab; stale-serial
      rejection after release.
- [ ] Keymap and repeat-info restored on release; clients that bound
      before routing was enabled are unaffected.
- [ ] Client disconnect while claimed; plugin unload.
- [ ] Manual: GTK 4 and Electron windows edited in the background while
      typing elsewhere (from our qualification runs).

## Open questions

1. Is a per-connection `SeatInterface` acceptable, or should routing live in
   `KeyboardInterface`/`PointerInterface` directly?
2. Should `enableWindowInputRouting()` be unconditional at startup, so every
   client is eligible (today clients that bound earlier are not)?
3. End vs. pause on user takeover?
4. Should KWin implement `gtk_shell1` for window identity, or should this
   go through a desktop-neutral protocol?
5. Should the list of privileged protocols that make a client ineligible
   be configurable? (On `master` it must name `ext_data_control_*`, which
   replaced wlr data-control.)

Links: design proposal (`docs/upstream/window-control-portal.md` in
github.com/mosesmrima/linux-native-computer-use), qualification and
recordings (`docs/release-qualification.md`).
