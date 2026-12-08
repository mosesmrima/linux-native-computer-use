# linux-window on GNOME Wayland

What every `linux-window` command does in a stock GNOME Wayland session (no patched compositor),
and how to re-check it. The results below come from `tests/e2e_wayland.sh` on Debian 13, GNOME
Shell 48.7, GTK 4.18, xdg-desktop-portal 1.20.3 with xdg-desktop-portal-gnome 48.0, agent-desktop
1.4.0 (the bundled default adapter) and the native `--accessibility atspi` adapter.

## Command matrix

| Command | Wayland result |
| --- | --- |
| `select` (chooser), `select --app` (remembered app, no chooser), `grants`, `grants --revoke` | Works |
| `status`, `sessions`, `release` (later commands report "not active") | Works |
| `observe`, `press`, `set-text`, `clear`, `click`, `toggle`, `uncheck`, `expand`, `collapse`, `set-value` (slider, spin button), `scroll`, `select-option` on a tab list | Works, effect verified |
| `wait --text`, `wait --surface dialog`, `wait --surface dialog --gone`; actions inside the app's own dialog | Works |
| `apps`, `open APP_ID` (confirmation dialog, then the chooser) | Works |
| `screenshot` | Works through the xdg-desktop-portal ScreenCast window source. The desktop asks once per session in its Share Screen dialog; later screenshots reuse the cast. The PNG holds the window and its shadow only |
| `screenshot` after the person cancels Share Screen | Refused: "Start cancelled or denied"; later screenshots in that session are refused without asking again ("stay off until a new select") |
| `screenshot --backend x11` | Refused: no X11 display |
| `key` while the window is in the background | Refused: "key needs the approved window (or its dialog) to be the active window" |
| `key` while the window is focused (vercel adapter) | Delivered by agent-desktop through the desktop's input (Escape cleared Calculator's entry, effect verified). `ctrl+a` was accepted with no observable change, so the effect was reported unverified |
| `key` desktop shortcut (for example `alt+tab`) | Refused before sending: "a desktop shortcut that would act outside the selected window" |
| `key` with `--accessibility atspi` | Refused: "not supported by the atspi adapter" |
| `select-option` on a GTK 4 drop-down, `click` on a popover toggle (vercel adapter) | Refused by agent-desktop with `POLICY_DENIED`: opening the popup would take focus or need the pointer. The atspi adapter opens the popover through its AT-SPI action |

There is no XTEST on Wayland. linux-window itself never injects pointer input. Every refusal above
names its cause and tells the agent what to do instead.

## Fixes this test found

- `open` lost the bundled agent-desktop. It cleans its environment before launching the app, and that
  removed `DESKTOP_CONTROL_AGENT_DESKTOP`, which the installed `linux-window` sets. As a result
  `open` failed with "Install agent-desktop 1.4.0" unless `agent-desktop` was on `PATH`. The window
  session now keeps that variable. The launched app still never receives it.
- Wayland screenshots were monitor-sized. Without the native crop helper (`make window-capture`,
  which the npm kit does not ship), GNOME's window cast arrives as a full-monitor buffer (the
  window plus transparent padding), so Calculator came back as 1280x800 (442x698 with its shadow after
  the fix). The host now trims the transparent margins.

## Running the test

```sh
# Default Vercel adapter (use the bundled binary from an installed kit):
DESKTOP_CONTROL_AGENT_DESKTOP=~/.local/share/native-linux-computer-use/window-*/agent-desktop \
    tests/e2e_wayland.sh
tests/e2e_wayland.sh --accessibility atspi
tests/e2e_wayland.sh --only calculator      # or: fixture, open (repeatable)
LW_WAYLAND_KEEP_LOGS=/tmp/lw-logs tests/e2e_wayland.sh   # keep shell/portal logs and the screenshots
tests/e2e_wayland.sh --run CMD [ARG...]     # any command inside the disposable desktop
```

It needs `gnome-shell`, `pipewire`, `wireplumber`, `xdg-desktop-portal(-gnome)`, `gnome-calculator`,
PyGObject with GTK 4 and AT-SPI, and the GStreamer PipeWire source. It works from an X11 or Wayland
login, or from no login at all, and does not touch your session. It starts its own D-Bus session
bus, which gives it a private AT-SPI bus and its own portal processes. It also starts PipeWire,
WirePlumber and `gnome-shell --headless` with a 1280x800 virtual monitor, under a temporary HOME and
XDG directory tree. Everything is removed on exit. Run one at a time: each run starts a full GNOME Shell.

The test plays the human. It uses AT-SPI for the chooser, "Remember this app" and the `open`
confirmation. For the parts a headless shell cannot reach through accessibility, it uses the
test-only extension `tests/lw-e2e-human@native-desktop-control`. That extension switches windows
and clicks in the portal's Share Screen dialog, whose window list offers no usable accessibility
action. It refuses to load anywhere but this private desktop. The script also turns off GNOME's
first-login welcome dialog: its modal grab would otherwise keep keyboard focus from every window,
so no window could ever become active.

CI runs the same script in the `e2e-wayland` job on ubuntu-24.04, which ships GNOME 46. That job has
not been proven there yet, so it is marked `continue-on-error` until it runs green. Its logs and
screenshots are uploaded as an artifact.
