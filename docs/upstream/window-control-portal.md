# Design proposal: window-scoped control sessions

Status: draft for discussion, not submitted. Interface names are
placeholders until the xdg-desktop-portal maintainers agree on a shape.

## Goals

1. A client can ask the desktop for control of **one window the user picks**.
2. The user sees exactly which capabilities are requested (pixels, pointer,
   keyboard, accessibility tree) and which process or app asks.
3. Granted input reaches that window **without** moving the user's seat
   focus, pointer, pressed keys, grabs, activation or clipboard.
4. An indicator is always visible while any such session is active, with a
   one-click Stop.
5. Revocation is immediate and covers Stop, screen lock, window
   destruction/replacement, requester exit and user interaction with the
   controlled application.
6. The same session can expose the window's accessibility root, verified by
   the desktop, so an agent can mix semantic and visual actions on the
   same consented target.
7. Desktop-neutral: implementable by Mutter/GNOME Shell, KWin/Plasma and
   wlroots compositors.

Non-goals: controlling the whole desktop (RemoteDesktop already does that),
clipboard access, launching applications, controlling XWayland windows in
the first version, and independent control of two windows that share one
Wayland client connection.

## Option A: new portal `org.freedesktop.portal.WindowControl` (preferred)

A separate interface keeps the strong scoping visible in the API and avoids
changing the semantics of existing RemoteDesktop sessions.

```xml
<interface name="org.freedesktop.portal.WindowControl">
  <!-- Returns a Request; the Response carries session_handle. -->
  <method name="CreateSession">
    <arg type="a{sv}" name="options" direction="in"/>   <!-- handle_token, session_handle_token -->
    <arg type="o" name="handle" direction="out"/>
  </method>

  <!-- Opens the desktop's window picker. -->
  <method name="SelectWindow">
    <arg type="o" name="session_handle" direction="in"/>
    <arg type="s" name="parent_window" direction="in"/>
    <arg type="a{sv}" name="options" direction="in"/>
    <!-- options:
         capabilities u   bitmask: 1 PIXELS, 2 POINTER, 4 KEYBOARD, 8 ACCESSIBILITY
         restore_token s  as in ScreenCast v4 / RemoteDesktop v2
         persist_mode u   0 none, 1 while running; 2 (until revoked) MAY be refused -->
    <arg type="o" name="handle" direction="out"/>
  </method>

  <!-- Response results:
       capabilities u            the subset the user actually granted
       window a{sv}              { "title": s, "app_id": s, "size": (ii) }
       streams a(ua{sv})         one PipeWire window stream if PIXELS was granted,
                                 with "mapping_id" for the EIS region
       accessible (so)           AT-SPI unique bus name + root object path, only if
                                 ACCESSIBILITY was granted and the desktop verified it
       restore_token s -->
  <method name="Start">
    <arg type="o" name="session_handle" direction="in"/>
    <arg type="s" name="parent_window" direction="in"/>
    <arg type="a{sv}" name="options" direction="in"/>
    <arg type="o" name="handle" direction="out"/>
  </method>

  <method name="OpenPipeWireRemote">
    <arg type="o" name="session_handle" direction="in"/>
    <arg type="a{sv}" name="options" direction="in"/>
    <arg type="h" name="fd" direction="out"/>
  </method>

  <!-- libei socket whose devices are bound to the window's input context.
       Exactly one region per absolute device, in window-local logical pixels,
       matching the stream's mapping_id. -->
  <method name="ConnectToEIS">
    <arg type="o" name="session_handle" direction="in"/>
    <arg type="a{sv}" name="options" direction="in"/>
    <arg type="h" name="fd" direction="out"/>
  </method>

  <!-- Emitted when the desktop pauses input because the user interacted with
       the controlled application; the session stays alive and input resumes
       only after the client calls Resume and the desktop agrees. -->
  <signal name="Paused">
    <arg type="o" name="session_handle"/>
    <arg type="a{sv}" name="details"/>    <!-- reason s: "user-input", "modal", "geometry" -->
  </signal>
  <method name="Resume">
    <arg type="o" name="session_handle" direction="in"/>
    <arg type="a{sv}" name="options" direction="in"/>
  </method>

  <property name="AvailableCapabilities" type="u" access="read"/>
  <property name="version" type="u" access="read"/>
</interface>
```

Session end uses the normal `org.freedesktop.portal.Session.Closed` signal.

### Why libei for input

libei already provides device negotiation, keymaps, frames, scroll and
button semantics, and is implemented by Mutter and KWin. The only change is
*where* the compositor attaches the devices: to the window's logical seat
rather than the desktop seat. Key events then reach the granted surface
through the client's existing `wl_keyboard`, with the logical seat's own
modifier and pressed-key state. A compositor that cannot provide this must
not advertise `POINTER`/`KEYBOARD` in `AvailableCapabilities`.

Text entry beyond the keymap (emoji, scripts the keymap cannot produce)
remains a known gap. Our prototype sends temporary per-client keymaps; a
cleaner option for upstream is a window-scoped `text-input`/input-method
path, or a libei text extension. This is listed as an open question.

### Backend interface `org.freedesktop.impl.portal.WindowControl`

Mirrors the frontend (`CreateSession`, `SelectWindow`, `Start`) with the
usual `handle`, `app_id`, `parent_window` arguments. The backend owns the
picker UI, the indicator and the Stop action. The frontend enforces the
usual sandbox checks and app-ID attribution, and refuses calls from any
sender other than the session owner.

## Option B: extend RemoteDesktop with a window-scoped session

Add a `window` value to `SelectDevices` options (or a new `SelectWindow`
method) so a RemoteDesktop session can be restricted to one window, with
EIS devices on that window's input context. This reuses more code but
changes the meaning of devices and of `NotifyKeyboard*` for such sessions,
and existing clients could misinterpret a window-scoped session as
desktop-wide. We propose Option A and list B as an alternative for the
maintainers to choose.

## Compositor contract (what a backend needs from Mutter/KWin)

Each item is implemented in our private patches and maps to a commit in
[patches/](patches/README.md).

| Requirement | Behaviour |
| --- | --- |
| Logical input context per controlled client | Not advertised as a `wl_seat`; owns focus, modifiers, pressed keys, pointer position and buttons. Created or attached before routing; clients keep their resource IDs. |
| Surface binding | Bound to one live toplevel. Destroying, unmapping or replacing the surface ends the grant. Subsurfaces, popups and modal children pause the grant in the first version. |
| Window-local coordinates | Map through current geometry, scale and transform; refuse points outside the surface input region. |
| Human priority | Before the desktop seat gives focus, pointer entry or a touch point to the controlled client, end (or pause) the grant and then deliver the human event exactly once. |
| Authority containment | No selection reads or writes, no `xdg_activation`, no serial-based grabs, moves, resizes or window menus for the controlled client; serials issued by the logical context stay invalid after release. Refuse clients holding desktop-wide privileged protocols. |
| Capture | Window-only frames from the compositor's existing window screencast path, with a frame generation so the client can tell when coordinates may be stale. |
| Accessibility identity | Only return an AT-SPI root that the client published on that surface (gtk-shell v7 today) and whose bus peer matches the Wayland client's credentials. |
| Revocation ordering | After Stop is acknowledged, accept no new events and produce no new frames; drop queued work. |
| Indicator | Always visible while any grant exists, naming the controlled window(s) and offering Stop. |

## Security considerations

- **Consent is per window, per session.** Persistence (restore tokens) is
  limited to "while the requesting app is running" unless the desktop
  explicitly allows more; restore must fail if the window is gone.
- **The indicator cannot be hidden** by the controlled application or by the
  requester; it is drawn by the shell.
- **Capability separation.** Pixels, input and accessibility are listed and
  granted separately; a capture-only grant gives no input or tree.
- **Confused deputy.** The requester cannot name the window; only the
  picker result counts. The accessibility root is never accepted from the
  requester.
- **Shared connections.** Two toplevels of one client share keyboard focus
  in most toolkits; the desktop must refuse a second grant on the same
  connection or report that both windows are affected.
- **Effects inside the app are not limited.** A granted click can save,
  send or delete within the application. The consent text must say so.
- **Lock screen and greeter** always end sessions; no input reaches a locked
  session.

## Open questions

1. Option A or B?
2. Should user takeover end the session (our prototype) or `Pause` it with an
   explicit `Resume` (better UX for long agent tasks)?
3. How to identify the requester to the user for unsandboxed callers (PID
   and executable today)?
4. Text input beyond the keymap: per-client temporary keymaps, a libei text
   extension, or a window-scoped input method?
5. Should accessibility identity move from gtk-shell to a desktop-neutral
   protocol (for Qt, Electron, wlroots compositors)?
6. Multiple concurrent sessions: is a per-desktop limit needed?
7. Interaction with `persist_mode=2`: allowed at all for input?
