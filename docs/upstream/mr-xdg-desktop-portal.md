# Draft proposal: xdg-desktop-portal — WindowControl portal

Target: https://github.com/flatpak/xdg-desktop-portal. Start as a GitHub
**discussion or issue**; turn into a pull request (interface XML, frontend,
docs, tests) once the shape is agreed. Full design:
[window-control-portal.md](window-control-portal.md).

---

**Title:** Proposal: WindowControl portal for consented control of a single window

## Motivation

Accessibility tools, test automation and AI agents need to operate one
application window while the user keeps using the rest of the desktop.
The existing portals cover neighbouring cases:

- ScreenCast can share one window's pixels;
- RemoteDesktop plus libei can inject input, but into the desktop seat, so
  keys follow the user's keyboard focus;
- InputCapture redirects physical input to an application.

None lets an application, with the user's consent, send pointer and
keyboard input to a **background** window without moving the user's
focus, and none ties a window's accessibility tree to the window the user
picked. On Wayland this can only be done by the compositor.

We have prototyped the compositor side for Mutter 48.7 and KWin 6.3.6
(per-client hidden input contexts, takeover on user interaction, clipboard
and activation containment, a picker and a Stop indicator) and qualified it
with GTK 4, VS Code and Electron 37 applications on Debian 13. Patches and
recordings: github.com/mosesmrima/linux-native-computer-use
(`docs/upstream/`, `docs/release-qualification.md`).

## Proposed API (summary)

`org.freedesktop.portal.WindowControl`, session-based like ScreenCast:

- `CreateSession(options) → handle`
- `SelectWindow(session, parent_window, options) → handle` with
  `capabilities` (PIXELS, POINTER, KEYBOARD, ACCESSIBILITY),
  `restore_token`, `persist_mode`
- `Start(session, parent_window, options) → handle`; results contain the
  granted `capabilities`, window metadata, a PipeWire window stream with
  `mapping_id`, an optional verified AT-SPI root `(so)`, and a
  `restore_token`
- `OpenPipeWireRemote(session, options) → fd`
- `ConnectToEIS(session, options) → fd`: libei devices bound to the
  window's input context, one region in window-local coordinates
- `Paused` signal and `Resume(session, options)` for user takeover
- properties `AvailableCapabilities`, `version`

A matching `org.freedesktop.impl.portal.WindowControl` backend interface
lets xdg-desktop-portal-gnome, -kde and -wlr implement the picker,
indicator and compositor plumbing.

An alternative is a window-scoped mode of RemoteDesktop; we prefer a
separate interface so existing RemoteDesktop clients never mistake a
window-scoped session for a desktop-wide one.

## Security

- The requester cannot name the window; only the backend picker result
  counts. Reopened or replaced windows need a new grant.
- Pixels, input and accessibility are separate capabilities.
- The backend must show an always-visible indicator with Stop and must end
  sessions on lock, window destruction and requester exit.
- Input never moves the user's seat focus, pointer or clipboard; the
  backend must pause or end the session when the user interacts with the
  controlled application.
- The accessibility root is only returned when the backend verified that
  the application published it on that window's surface and that the bus
  peer matches the Wayland client.
- No clipboard access through this portal.
- Persistence beyond the requester's lifetime should be refusable by
  backends and is discouraged for input.

## Test plan

- [ ] Interface XML and generated docs (`data/`, `doc/`).
- [ ] Frontend unit tests with the test backend in `tests/` covering
      session lifecycle, capability negotiation, sender checks, restore
      tokens and `Closed`/`Paused` emission.
- [ ] Sandbox tests: app-ID attribution, refusal for non-owner senders.
- [ ] Backend prototypes in xdg-desktop-portal-gnome and -kde against the
      Mutter and KWin RFC branches.

## Open questions

1. New interface (preferred) or RemoteDesktop extension?
2. End or pause on user takeover?
3. Is ACCESSIBILITY in scope for a portal, or should identity come from a
   separate accessibility-portal effort?
4. How should text input beyond the keymap work (libei extension,
   window-scoped input method)?
5. Should backends be allowed to grant several windows in one session?
