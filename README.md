# Linux Native Computer Use

[![CI](https://github.com/mosesmrima/linux-native-computer-use/actions/workflows/ci.yml/badge.svg)](https://github.com/mosesmrima/linux-native-computer-use/actions/workflows/ci.yml)
[![npm](https://img.shields.io/npm/v/linux-native-computer-use)](https://www.npmjs.com/package/linux-native-computer-use)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

**Let an AI agent work in one Linux window you choose, while you keep typing in another.**

You pick the window in a native dialog. The agent reads its controls, presses buttons and fills in fields in the background, without taking your pointer, keyboard focus or clipboard. You can stop it at any moment. Works natively with **any coding agent that can run a shell command**: Claude Code, Codex, Gemini CLI, Cursor, GitHub Copilot, opencode, Goose, Amp, Windsurf. A bundled Agent Skill teaches each agent how to use it.

It combines the Linux desktop's own interfaces: AT-SPI accessibility, XDG RemoteDesktop/ScreenCast portals, PipeWire capture and libei input, plus optional patched Mutter/KWin builds that scope pixels and input to a single window.

## Quick start

```sh
npm install -g linux-native-computer-use
linux-native-computer-use setup            # installs linux-window and codex-window in ~/.local/bin
linux-native-computer-use skills install   # teaches your agents to use it (add --codex-rule for Codex's sandbox)
linux-native-computer-use doctor           # checks this desktop and explains any fixes
```

Then ask your agent: *"Use the Calculator to compute 24 × 7."* A chooser opens and you pick the window. The agent then drives it with plain commands ([guide](docs/agents.md)):

```sh
linux-window select          # you pick the window (or: open APP_ID, after you click Allow)
linux-window observe         # controls, text, dialogs and handles as JSON
linux-window press HANDLE    # or: set-text, click, toggle, select-option, set-value, scroll, key, wait ...
linux-window screenshot      # PNG of that window only, for vision-capable agents
linux-window release
```

Or run a dedicated, locked-down Codex turn without an agent session:

```sh
codex-window --prompt "Use the Calculator buttons to compute 24 times 7 and verify the result."
```

Stop access any time with `linux-window release`, `codex-window stop`, the notification's **Stop** button, or **Stop agent access** in the tray indicator (KDE, or GNOME with the AppIndicator extension).

## Modes

| Mode | Command | Needs | Agent can |
| --- | --- | --- | --- |
| Agent commands | `linux-window select/observe/press/set-text/…` | Any GNOME/KDE desktop with AT-SPI, Wayland or X11 | Your agent reads controls and the app's own dialogs, presses, toggles, selects, sets values, scrolls and types into fields, with each action verified; takes screenshots of that window only |
| Codex turn (accessibility) | `codex-window --prompt …` | Same, plus a signed-in Codex | A dedicated, locked-down Codex turn does the same |
| Compositor | `codex-window --compositor --prompt …` | Debian 13 with the bundled patched GNOME 48.7 or KWin 6.3.6, Wayland login | See, click and type in one already-open surface |
| Visual (Qt) | `codex-window --visual --prompt …` | Qt 6 Widgets app started with `codex-window launch` | Window image, clicks and text |
| Monitor | `python3 -m desktop_control codex-window --monitor ask …` | XDG portal consent | See a whole monitor and send input to it |

On GNOME Wayland every agent command works, with two kinds of exception. `key` reaches only the focused window (and needs the default agent-desktop adapter). Popup openers that would need the pointer are refused with a reason. See [linux-window on Wayland](docs/wayland.md) for the full matrix.

## Requirements

- Linux x86-64 or arm64 (aarch64) for agent commands and accessibility turns, on GNOME/KDE desktops with system Python 3.11+, PyGObject, GTK 4 and AT-SPI. On arm64, `setup` downloads the upstream agent-desktop 1.4.0 aarch64 archive and verifies its pinned SHA-256.
- Compositor mode is optional. Its patched packages are not in the npm package: `linux-native-computer-use compositor list|download|install` fetches them from this repository's `compositor-vN` GitHub Releases and verifies each file against the SHA-256 pinned in the npm package. The qualified builds and the nested preview target **Debian 13 (trixie) amd64**.
- `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-atspi-2.0 gir1.2-gdkpixbuf-2.0`
- For Codex turns: the Codex desktop app or CLI, signed in.

## Commands

```text
linux-native-computer-use setup | skills install [--codex-rule] [--claude-permission] | doctor | uninstall | verify | kit-path | compositor list|download|install | preview | run | codex
linux-window select [--pid PID | --app APP] [--no-verify] | open APP_ID | apps | grants [--revoke APP]
linux-window observe | press | set-text | click | toggle | check | uncheck | select-option | expand | collapse
linux-window scroll | set-value | clear | key COMBO | wait | screenshot | status | sessions | release
codex-window --prompt TASK [--pid PID] [--compositor | --visual] [--timeout SECONDS]
codex-window doctor | stop [SESSION_ID] | launch APP [ARGS] | --version
```

Every command has `--help`.

## Documentation

- [Agent guide (Claude Code, Codex, Gemini, Cursor …)](docs/agents.md) · [Troubleshooting](docs/troubleshooting.md) · [Security model](SECURITY.md)
- [npm kit guide](integrations/npm/README.md) · [Compositor login setup](docs/compositor-login.md) · [Compositor trial report](docs/compositor-trial.md)
- [Release qualification](docs/release-qualification.md) · [Verification results](docs/verification.md) · [Platform parity](docs/platform-parity.md) · [Comparison with Vercel agent-desktop](docs/comparison.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Publishing](docs/publishing.md)
- [Upstream proposals for stock GNOME and KDE](docs/upstream/README.md): portal design, draft merge requests and our compositor changes as reviewable patch series

## How it compares

| | This project | Full-desktop agents (screenshots + global input) | Container/VM agents |
| --- | --- | --- | --- |
| Works in your live session | Yes | Yes | No, separate desktop |
| You keep using the computer during a turn | Yes, input stays on your seat | No, they move your pointer and focus | Yes |
| Scope of access | One window you pick | Whole screen | Whole virtual desktop |
| Native Wayland on GNOME and KDE | Yes | Often X11 or wlroots only | n/a |
| Revocation | Stop command, notification, tray, window close | Kill the process | Stop the container |
| Consent | Native chooser per window; optional per-app "Remember"; opening an app needs your Allow | OS-level permission, then any app | n/a |

---

# Detailed guide

The Debian experimental2 build supports two independent agents and foreground typing on patched GNOME and KDE. Updated recordings, supported inputs, installation results and known limits are in the [release qualification](docs/release-qualification.md). On the matching GNOME build, `linux-native-computer-use preview` opens a second desktop; see the [npm package guide](integrations/npm/README.md) for starting Codex there. Maintainers can rebuild the npm tarball from the verified offline kit with `integrations/package-npm`; compositor release assets are built with `integrations/release/compositor-release` (see [publishing](docs/publishing.md)).

## Compositor trials for already-open windows

The experimental compositor backends grant access to a native Wayland surface after its application has opened. The installed host invokes them with `codex-window --compositor --prompt "…"` in a session running the matching desktop build. It asks the desktop to pick the exact window, leaves foreground typing on its existing seat, and revokes the grant on human takeover. The [compositor trial report](docs/compositor-trial.md) includes recordings, reproduction commands and the tested compatibility limits.

The matched Debian 13 amd64 backend packages support explicit per-user session activation. [Install in a Wayland login and revert](docs/compositor-login.md)

## See, click and type in an approved window

Visual control is available for ordinary raster Qt 6 Widgets windows on Wayland. Start the application with the included Qt plugin. Open the document you want to share and then request a turn. For example:

```sh
codex-window launch featherpad --standalone &
codex-window --visual --prompt "Read the document, click in its editor and type a short summary."
```

Select the window and click **Allow window control** in the target application's own dialog. If you specify `--pid PID` and the process has one eligible window, the request opens that confirmation directly. You can work in another app during the turn. Use `codex-window stop` to end it. Supported Qt main windows also offer **Stop window control** on their menu bar.

The host verifies the endpoint belongs to the selected process. The Qt plugin verifies the accessibility bus owner and resolves the exact accessible ID back to its live top-level widget. It renders that widget into an image and delivers mouse events directly to a child of the same widget. Text is committed to the supported editor selected by the last click. The desktop pointer, system keyboard focus and clipboard are independent of these actions. A click uses a single-use token for the current image. Changed images require a new capture.

The bridge supports standard Qt line edits, text edits and plain-text edits. OpenGL, Qt Quick, embedded native surfaces, separate menus and unsupported editors can refuse visual operations. An application must load the plugin at startup. Existing windows in an application running without the plugin can still use the accessibility-only mode where supported. The compositor path also works with a pre-opened GTK window on the tested GNOME and KDE builds. Signed-in Codex turns edited an already-open Electron 37.2.3 window on both patched compositors while a separate foreground editor kept receiving every keystroke. [Supported surfaces and recordings](docs/compositor-trial.md)

To build and install visual support, use `make install-visual-window`. The plugin requires a C++17 compiler, compatible Qt 6 Widgets, Network and D-Bus development packages, pkg-config and Qt's moc. The prebuilt x86-64 visual bundle includes the plugin. Its tested runtime is Debian 13 with Qt 6.8.2.

## Install one-window background control

The installed `codex-window` command uses a native GTK picker, Vercel Labs agent-desktop 1.4.0 and the bundled Codex App Server. Choose the target, switch to your other app, and keep typing. Codex can read its accessible controls, activate supported buttons and replace supported text fields. The picker authorizes this individual turn.

```sh
make install-window
~/.local/bin/codex-window --prompt "Use the Calculator buttons to compute 24 times 7 and verify the result."
```

The installer verifies the pinned Linux release archive and installs under your user account. Supply `AGENT_DESKTOP_ARCHIVE=/path/to/archive.tar.gz` to use a local archive. It needs Linux x86-64 or arm64, system Python 3.11 or newer, PyGObject, GTK 4, AT-SPI and a configured Codex engine. This release was exercised on x86-64. An optional `--pid PID` narrows the chooser to one application. Run `codex-window stop` to revoke its access, or use the Stop action on desktops that display actionable notifications. With multiple active turns, use the session ID printed by the command.

The model receives window-specific accessibility tools. A desktop picker for video capture has a separate authority on stock GNOME and KDE. Accessibility-only turns expose tree operations. Visual turns use a separately opted-in Qt application for window images and input. GTK controls with stable Vercel references use the Vercel action. Supported Qt controls can use an exact native AT-SPI action. The existing PipeWire and libei backend is available for explicitly shared monitor sessions. The installed command runs a dedicated Codex turn. Integration with the stock desktop app’s `@Computer` entry is pending.

To create an archive to run on another compatible Linux desktop of the same architecture, add `WINDOW_BUNDLE=/absolute/path/to/a-new-file.tar.gz` to the install command. Extract it and run `./codex-window/codex-window --prompt "..."`. The host supplies GTK, AT-SPI and the Codex engine.

## Run Codex on a window

From this checkout, open the native window chooser and give the installed Codex engine a task.

```sh
/usr/bin/python3 -m desktop_control codex-window --prompt "Read the selected window and tell me which controls are available."
```

The selected window's exposed controls and supported editable text go to your configured model. The default mode can observe controls, activate buttons and replace an observed editable field in the background. It uses the Vercel adapter when the pinned CLI is available and the native AT-SPI adapter otherwise. The installed command always requires the pinned adapter. It needs no monitor grant. Two commands can operate independent windows at once. Each command reserves its selected window against other writers using this client.

Supply a PID to filter the chooser. For repeatable work, take an exact provider and object path from `windows` and pass them explicitly.

```sh
/usr/bin/python3 -m desktop_control windows "$pid"
/usr/bin/python3 -m desktop_control codex-window "$pid" --window "$provider" "$path" --prompt "Read the status in this window."
```

Add `--monitor ask` for a desktop consent dialog that shares a monitor and its foreground input. Use `--monitor restore` for a previously saved grant. In that mode the model can also see the monitor, click a screenshot coordinate and send a key to the focused app. The monitor may show other apps. The selected accessibility window stays the target of semantic actions. The desktop's Stop control ends the combined turn. For the installed engine the command uses App Server dynamic tools. Use `--codex` to specify a compatible binary. The normal desktop app's Linux `@Computer` entry remains a separate integration.

The [recorded model turn](recordings/native-wayland-codex.mp4) shows the installed engine editing and saving in FeatherPad on GNOME. To reproduce it on a machine with the test dependencies and a configured Codex model, supply a new absolute MP4 filename. The runner uses a disposable desktop and a synthetic file. The recorder requires the GStreamer x264 encoder, H.264 parser, MP4 muxer, and FFmpeg with libass.

```sh
DESKTOP_CONTROL_TEST_FEATHERPAD="$(command -v featherpad)" \
DESKTOP_CONTROL_TEST_CODEX=/usr/lib/chatgpt/resources/codex \
DESKTOP_CONTROL_TEST_EIS_HELPER="$PWD/build/desktop-control-eis-key" \
DESKTOP_CONTROL_RECORD_TURN="$PWD/wayland-edit.mp4" tests/run_headless_semantics.sh
```

## Build and verify

On Debian 13, use system Python with `python3-gi`, `gir1.2-atspi-2.0`, `gir1.2-gtk-4.0`, `gir1.2-gstreamer-1.0`, `gir1.2-gdkpixbuf-2.0`, `gstreamer1.0-pipewire`, `gstreamer1.0-plugins-base`, and `gstreamer1.0-plugins-good`. Build with `make`, using a C compiler, pkg-config, `libei-dev` (libei 1.1+), `libxkbcommon-dev`, `python3-dev`, `python-gi-dev`, and `libgstreamer-plugins-base1.0-dev`. To build only the keyboard helper, run `make build/desktop-control-eis-key`. The isolated test also uses GNOME Shell, PipeWire, WirePlumber and `dbus-run-session`.

```sh
python3 -m desktop_control probe
DESKTOP_CONTROL_TEST_EIS_HELPER="$PWD/build/desktop-control-eis-key" \
  DESKTOP_CONTROL_TEST_CODEX=/usr/lib/chatgpt/resources/codex \
  DESKTOP_CONTROL_TEST_PORTAL_PROMPT=1 \
  tests/run_headless_semantics.sh
```

For an opt-in end-to-end model test, set `DESKTOP_CONTROL_TEST_CONFIGURED_MODEL=1` in the GNOME runner. It sends a disposable window with synthetic text to your configured model and verifies the actual GTK state after the turn.

The probe reads advertised capabilities. The test runs a GTK fixture on a private GNOME compositor, D-Bus connection, and PipeWire server. It checks semantic activation, a real frame, keyboard delivery, and compositor session cleanup. The optional Codex binary runs with a temporary configuration and a loopback scripted model. The portal prompt check observes the unapproved dialog and waits for the request to close.

Run `tests/run_parallel_gnome_smoke.sh` with the same EIS helper to test independent keyboard input and capture across two private GNOME desktops. Set `DESKTOP_CONTROL_TEST_COEXISTENCE=1` for the single-desktop test with background Calculator actions during foreground input. Set `DESKTOP_CONTROL_TEST_LATENCY=1` to measure keyboard delivery and fresh capture in the single-desktop test.

On a system with KWin, the matching compositor plugins and the KDE desktop portal, `tests/run_headless_kde.sh` starts a disposable virtual KWin instance and exercises the public session setup calls. Set `DESKTOP_CONTROL_TEST_KDE_REMOTE=1` with the EIS helper to exercise the actual KDE consent dialog, monitor capture, native input, and the scope check for combined window capture. The KDE consent tests also need the Plasma workspace QML modules.

On this laptop the compiled input module and helper resolve Debian's libei runtime from `build/lib` in the checkout. They run without setting a temporary library path.

The Sky adapter keeps a native EIS connection open across keyboard chords and pointer gestures. It uses the compositor's keyboard map and maps the screenshot to an absolute pointer region. Build the module with `make eis-input`. Set `DESKTOP_CONTROL_SKY_INPUT=eis` to require native input. Auto mode uses portal D-Bus input when the module cannot load. Smooth scrolling requires EIS.

Point the installed Sky Linux runtime at the repository's `integrations/sky-wayland` executable using `OAI_SKY_LINUX_BIN`. It restores the user's saved grant by default. Set `DESKTOP_CONTROL_SKY_CONSENT=session` to request a fresh, nonpersistent grant from the desktop. Both modes take the same local controller lock. The adapter operates the selected monitor's shared seat. A Shift-drag or keyboard chord goes to the current keyboard focus, which can differ from the window under the pointer.

Set `DESKTOP_CONTROL_TEST_POINTER=1` in either headless runner to exercise this through the installed Sky JavaScript client and the compositor's own consent dialog. The test verifies colored screenshot marks, a held Shift-drag, double click, four scroll directions, a timed three-key chord and a layout-resolved plus sign. The parallel GNOME runner also accepts this flag to synchronize two independent Sky clients.

On GNOME, the panel's **Stop Screen Sharing** button ends the current session. On KDE, choose **End** from the portal's tray item. The adapter drops its input connection, capture reader, temporary screenshot files and input lock even when the host is idle. To verify this in a disposable desktop, set `DESKTOP_CONTROL_TEST_REVOKE=1` in either headless runner. Use `DESKTOP_CONTROL_TEST_REVOKE=hold` to interrupt an in-progress key hold. Both tests check whether a new process can restore the remembered grant after stop and whether forgetting that authorization requires a new prompt. The measured results are in [verification](docs/verification.md).

Capture one desktop-approved window without requesting any input devices.

```sh
python3 -m desktop_control capture --source window --output selected-window.png
```

The desktop selects the source. The client checks the type reported by the portal and uses the frame's crop metadata when supplied by the compositor. Set `DESKTOP_CONTROL_TEST_WINDOW_CAPTURE=1` to exercise window selection and closure with the two-window GTK fixture.

The accessibility client can target an exact window even when several windows share a title. Get the provider and path from `windows`, then pass both back when inspecting or activating a button.

```sh
python3 -m desktop_control windows "$pid"
python3 -m desktop_control inspect "$pid" --window "$provider" "$path"
python3 -m desktop_control activate "$pid" --window "$provider" "$path" --name Apply
```

These commands use the running accessibility session. The public ScreenCast grant currently provides no verified relation to the selected accessibility object. See [window scope](docs/window-scope.md) for the isolated compositor binding and the public contract needed to grant both capabilities together.

Set `DESKTOP_CONTROL_TEST_CODEX_WINDOW=1` and `DESKTOP_CONTROL_TEST_CODEX` to exercise the window command, concurrent writers and optional shared monitor in either private desktop runner. Set `DESKTOP_CONTROL_TEST_SEMANTIC_WINDOW=1` to exercise duplicate-title and stale-handle checks on GNOME or KDE. Set `DESKTOP_CONTROL_TEST_WINDOW_BINDING=1` for the isolated Mutter binding test. Use the private PipeWire plugin variables below for the GNOME binding test on PipeWire 1.4.2.

Mutter puts window captures in a monitor-sized buffer and reports the actual window bounds separately. PipeWire's GStreamer plugin in Debian 13 loses that metadata in version 1.4.2. PipeWire 1.6 includes the fix. To use the fix with the stock 1.4.2 session, build a private plugin from the [official PipeWire 1.4.2 source](https://github.com/PipeWire/pipewire/tree/1.4.2). This also needs `libpipewire-0.3-dev`, `libspa-0.2-dev` and `libdrm-dev`.

```sh
integrations/build-pipewire-1.4.2-crop-compat.sh /path/to/pipewire-1.4.2
GST_PLUGIN_PATH_1_0="$PWD/build/gstreamer" GST_REGISTRY="$PWD/build/gstreamer/registry.bin" \
  python3 -m desktop_control capture --source window --output selected-window.png
```

To use the live portal, launch `python3 tests/gtk_fixture.py` in a graphical Wayland session and run the following with its PID:

```sh
python3 -m desktop_control inspect <fixture-pid>
python3 -m desktop_control demo <fixture-pid> --output fixture.png
```

Select the fixture window in the GNOME consent dialog, enable remote interaction, and focus the fixture after approving. The demo sends F8 once, checks that the fixture received it, captures one frame and closes the session. Use `--input dbus` to exercise the portal's alternate input transport.

See [verification results](docs/verification.md) for observed behavior and [platform parity](docs/platform-parity.md) for the macOS and Windows capability map, concurrency design, and Linux acceptance tests. The [architecture research brief](https://chatgpt.com/space/page_c05100d47a788191bd2bf8fd47224eb0) covers the wider project.

## License and releases

Original project code is available under [GPL-3.0-or-later](LICENSE). [Third-party notices](THIRD_PARTY.md) describe the bundled components. The [CycloneDX bill of materials](bom.cdx.json) lists the native packages, vendor executable archive, and corresponding source archives shipped on npm. See [Publishing](docs/publishing.md) for the release procedure.
