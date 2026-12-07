# Window control at the compositor

For the experimental2 compositor builds, see [two concurrent grants, GTK window identity, input coverage and release qualification](release-qualification.md). The recordings below document earlier builds.

The experimental Mutter 48.7 and KWin 6.3.6 backends let an operator select an already-open native Wayland window. The compositor must run the matching backend before applications connect. A window can then receive approval with its document and unsaved state intact. The recordings use disposable desktop sessions and the installed Codex engine through its App Server. The laptop’s ordinary login session uses its distribution compositor.

## Routing input through an open Electron window

The patched Mutter backend can route the devices already bound by Electron 37.2.3 to a private input context for the approved toplevel. The client keeps its Wayland connection and its document. The compositor restores the devices when a human takes over. The signed-in Codex model clicked the initially unfocused **Venue confirmation** field, typed `venue confirmed for friday` and verified the edit with a fresh capture. The Electron renderer independently recorded the trusted click and the exact text, and its existing `unsaved draft` remained in the other field. The foreground editor retained focus and received 224 out of 224 simulated keystrokes during the recorded run. [GNOME signed-in Electron recording](../recordings/mutter-already-open-electron-codex.mp4)

In a separate GNOME test the foreground typist held Shift while Electron received a 117-character payload containing all 95 printable ASCII characters. Native readback matched every character. Four unsupported requests were refused before changing the document. An unmodified GTK reader could access the human clipboard and primary selection with physical focus, received neither value with agent focus, and could read both again after Stop and physical refocus. A duplicate-title trial used visible window previews to distinguish red and green editors both called **Untitled**. Only the selected green window appeared in the agent’s frame.

**Released application.** On private GNOME the installed `codex-window --compositor` launcher and a signed-in Codex model edited a file already open in Visual Studio Code 1.149.0. VS Code used a new profile and its normal autosave setting. Independent file readback returned exactly `Venue notes\n\nvenue confirmed for friday`, where each `\n` represents a line break. In the published run both editors are visible. An independent driver sent 324 foreground characters and verified every one. This run used the library extracted from the Debian package with the regular session opt-in. The saved file’s modification time falls inside that typing interval. Earlier runs also passed with 256, 274 and 399 foreground characters. One heavily loaded run recorded an extra foreground `w` even though the file edit succeeded. The controller test now queues key-down and key-up together so a delayed round trip cannot prolong a synthetic tap. A changed frame can require Codex to recapture before clicking. This test used a stock editor without a renderer observer or debugging connection. [Watch the full VS Code run](../recordings/mutter-vscode-window-codex.mp4)

A separate GNOME test moved the human pointer into Electron after the agent typed `agent`. Human input appended one `q`. The original controller then lost access to screenshots, clicks and typing. An independent terminal Stop test also revoked an idle grant and refused a click carrying a previously valid frame token. Each host turn now opens its own D-Bus connection. A second controller in the same process cannot inherit the first turn’s identity.

The two-field test uses a stock Electron runtime, an instrumented renderer, native Wayland, software rendering, a US test layout and separate application connections. The observer records renderer events and values. Both deterministic and configured-model turns operate through the window-only tools. A separate run opened another window in the same Electron process before consent. Codex edited the approved window while the foreground GTK editor received 134 of 134 characters. The other Electron window retained both original fields and its renderer received zero input events. This exercises a sibling window present during the turn. Physically operating a sibling on that same Wayland connection invokes takeover. Protected surfaces, popup trees, hardware-rendered Electron and unrestricted text input remain outside these results.

With the matching library and typelib built as shown below, run the configured-model test in a private GNOME session. The control host is also available as `codex-window --compositor --prompt '…'` in a supporting session. `codex-window stop` waits for the compositor to acknowledge revocation.

```sh
COMPOSITOR_ELECTRON="$ELECTRON_BIN" COMPOSITOR_ELECTRON_MODE=positive \
  COMPOSITOR_SIGNED_IN=1 MUTTER_BUILD="$MUTTER_BUILD" tests/compositor-seat/run-gnome.sh
MUTTER_BUILD="$MUTTER_BUILD" tests/compositor-seat/run-gnome.sh --host-stop
MUTTER_CLIPBOARD_TEST=1 MUTTER_BUILD="$MUTTER_BUILD" tests/compositor-seat/run-gnome.sh
MUTTER_PICKER_TEST=1 MUTTER_BUILD="$MUTTER_BUILD" tests/compositor-seat/run-gnome.sh
```

## Overlap and latency on GNOME

A test raised a second, unapproved window from the Electron process directly over the intended click. The external recorder saw the covering window at that pixel. The input reached the approved editor underneath, and the overlapping window received zero renderer input events. The separate Notes app retained all 71 foreground characters during the published two-click run. Electron reported (142, 451) and (416, 451) for the two requested locations. An earlier single-click test passed with all 54 foreground characters. This recording uses the deterministic Codex test responder. [Watch the overlapping-window test](../recordings/mutter-electron-sibling-isolation.mp4)

A paired measurement captured 658 × 714 PNGs during a compositor build on this four-CPU laptop. Switching the host to bulk D-Bus byte-array decoding reduced median capture from 929 ms to 177 ms. With the new decoder, the median and p95 were 159 and 455 ms from a successful click to observed renderer receipt and 29 and 133 ms for a single character. Three warmups preceded 16 measured edits. The typist received all 347 foreground characters. Successful-click latency excludes seven refused stale clicks. Model inference and consent are outside these timings. [Raw samples, sample counts and CPU load](../recordings/gnome-electron-latency.json)

## How the grant works

The compositor's picker keeps a reference to the window the operator selects. The host pins the session-bus owner of the compositor. The compositor pins the caller's unique bus name. The model receives three tools to capture the selected surface, click a coordinate in its latest frame, and type. The model cannot supply a PID, title or different window handle.

A click consumes a fresh frame token. Both backends check the content again before dispatch. If a caret blink causes a refusal, the host can briefly reobserve the window and try a fresh token only if the entire PNG matches the original observation byte-for-byte. A changed document needs a new model observation. Both consent pickers show the requesting process ID obtained from the session bus. The original compatibility trial advertised a second seat. The new input-routing builds keep using the devices the selected client has already bound. The compositor delivers input only when a different Wayland client has foreground keyboard focus. Closing the surface, loss of the controller connection or session termination ends the grant. GNOME Shell adds a Stop control to the panel for the active grant. The current KWin plugin provides a compositor-owned Stop button. The host also publishes the grant's revocation-only terminal command. The human's keyboard uses the normal desktop seat. The test driver and recording process run outside the agent session.

KWin reads a shared-memory root buffer or renders the selected DMA-BUF-backed root into an offscreen framebuffer. Mutter reads the selected window actor and checks image dimensions against surface coordinates. Both decline unsupported surface trees. The command accepts up to 256 printable ASCII characters per request. The backend checks the entire string against its keyboard mapping before typing. The tests use a US layout. Mutter consults the active XKB mapping; KWin uses a separate US keymap for agent input and restores the desktop keymap at handoff. Unicode composition, IMEs, XWayland, compositor decorations, popup trees and unrestricted application coverage need separate work. Taking physical control of another window served by the target's Wayland connection ends independent input. The experiment supports one compositor grant at a time. A production deployment also needs a trusted caller identity and a reviewed desktop permission boundary.

## Earlier second-seat compatibility trials

The follow-up design compares alternatives to the second-seat trial, describes human takeover and clipboard handling, and defines the experiment that would establish independent Electron input. [Background input design](background-input-design.md)

A GTK 4.18.6 client on KWin bound the secondary keyboard and pointer when the seat was advertised at client startup. Granting access later required no app restart. In a separate test, loading the plugin after the same GTK version had mapped its window delivered a new seat announcement without a subsequent bind. GTK 4.18.6 queues seat initialization during registry enumeration and processes those callbacks while opening its display. [GTK Wayland display initialization](https://github.com/GNOME/gtk/blob/4.18.6/gdk/wayland/gdkdisplay-wayland.c)

Electron 37.2.3 uses Chromium 138.0.7204.100. In the private KWin session the Wayland connection owning its toplevel kept the first seat. A helper connection's device requests cannot establish input support for the actual window. After selecting Electron, each compositor returned a PNG of its window. On each desktop three independent clicks from fresh frames and the subsequent text request were refused. On GNOME the foreground editor retained focus and received all 11 characters typed during that check. Chromium’s seat initialization returns early once the connection already has a seat. [Chromium’s Wayland seat binding](https://github.com/chromium/chromium/blob/138.0.7204.100/ui/ozone/platform/wayland/host/wayland_seat.cc)

The Electron compatibility runs use a test driver that requires three independent click refusals and a typing refusal. It also checks the color of a heading rendered by Electron inside the captured pixels. On repeat runs the foreground GTK editor received all 13 simulated characters on GNOME and all 40 on KDE. [GNOME capture and refusal run](../recordings/mutter-electron-input-refusal.mp4) · [KDE capture and refusal run](../recordings/kwin-electron-input-refusal.mp4)

A subsequent KWin 6.3.6 virtual-desktop probe simulated a change in available hardware on the original seat after Electron 37.2.3 had opened its toplevel. Electron released its keyboard when capabilities were removed and requested a new keyboard and pointer on the same seat when they returned. The probe changed capabilities for the entire disposable seat. It establishes that Electron can reacquire devices without a restart. This probe predates the per-client routing implementation.

These measurements motivated routing a client’s existing input devices inside the compositor. The current results above supersede the second-seat results for the tested configurations.

## KDE verification

A signed-in Codex turn edited an existing file in released Visual Studio Code 1.149.0, using the installed host. VS Code autosaved the exact 39 bytes during the foreground typing interval. The published session loaded the libraries extracted from the Debian package using the regular compositor opt-in. The second editor received all 640 simulated foreground characters. Two other runs passed with 520 and 720 foreground characters. Model turns can still end without editing when the model cannot resolve focus or a changing frame; the acceptance test checks the real file. [Watch the full KDE VS Code run](../recordings/kwin-vscode-window-codex.mp4)

On the patched KWin 6.3.6 desktop, the installed host and a signed-in Codex model edited an already-open Electron 37.2.3 window and captured the result. Electron recorded a trusted click and the exact field value `venue confirmed for friday`. The existing draft stayed intact. The second window in the same Electron process recorded zero input events. The independent foreground GTK editor received all 360 keystrokes and kept focus. Both the runtime library and the new plugin were verified in the running compositor's loaded mappings. The client’s wire trace showed the ordinary seat. This recording runs at original speed. [Watch the 38-second KDE Electron run](../recordings/kwin-already-open-electron-codex.mp4)

In a separate routed GTK test, the approved document received all 95 printable ASCII characters. A mixed unsupported string was refused before any character was typed. The foreground client received its independent sequence intact. In the Electron handoff test the foreground typist retained a held Shift and produced exactly `hA` while Electron received all printable ASCII. Moving the physical pointer into Electron revoked the grant. Its original caller lost capture, click and type. The returning typist appended one `q` and pasted the seeded clipboard into Electron. The ordinary and primary selection offers appeared only after handoff.

In the repeated-click regression, Electron recorded trusted pointer coordinates (124, 358) and (331, 358). The second click moved the requested 207 logical pixels while the unapproved sibling covered its location. The covering window received zero input events. [Watch the KDE sibling window test](../recordings/kwin-electron-sibling-isolation.mp4)

A separate fully occluded Mesa `es2gears_wayland` window on KWin supplied a 300 × 300 DMA-BUF. The selected-window image had the expected geometry, orientation and gear colors while the recorder saw the covering GTK window. The virtual seat in this test had a keyboard only. Click and type were refused and the native Stop button revoked capture. The Electron and VS Code recordings used software rendering.

**Earlier GTK recording.** A signed-in Codex model captured an open GTK document, clicked in it, typed “venue confirmed for friday” and captured the result. Independent application readback confirmed the target string and all 440 foreground characters. The second GTK editor was the active window while the agent worked. The video records the real KWin Wayland desktop nested inside a private Xvfb window. Xvfb supplies the test operator's input and the independent monitor recording. Both applications themselves use Wayland. [Watch the full model run](../recordings/kwin-already-open-gtk-codex.mp4)

Use the source and development dependencies matching the installed KWin 6.3.6 package. Build the patched core first, then point CMake at its build tree or a private install of its development files when building the plugin. The test requires Xvfb, xdotool, ImageMagick, Tesseract with English data, ffmpeg, the normal desktop Python dependencies and the bundled Codex engine.

```sh
patch -d "$KWIN_SOURCE" -p1 < native/kwin-window-control/kwin-6.3.6.patch
cmake -S "$KWIN_SOURCE" -B "$KWIN_BUILD" -DBUILD_TESTING=OFF
cmake --build "$KWIN_BUILD" --target kwin
# Configure against the matching KWin development package and patched headers.
cmake -S native/kwin-window-control -B build/compositor-seat -DCMAKE_PREFIX_PATH="$KWIN_DEV_PREFIX"
cmake --build build/compositor-seat
KWIN_TRIAL_LIBRARY_DIR="$KWIN_BUILD/bin" KWIN_TRIAL_PLUGIN_DIR="$PWD/build/compositor-seat" \
  COMPOSITOR_ELECTRON="$ELECTRON_BIN" COMPOSITOR_ELECTRON_MODE=positive \
  tests/compositor-seat/run-kwin.sh
```

Set `COMPOSITOR_SIGNED_IN=1` to use your configured model and account with the synthetic document. The runner prints the directory containing the independently verified values and monitor recording. A separate compatibility probe can advertise a seat after applications have already opened. An ordinary login requires both the matching package and explicit session activation. The automated test drivers remain restricted to their disposable desktops. [Opt-in login and rollback](compositor-login.md)

## GNOME verification and build

In a private GNOME Shell session, the signed-in model captured the selected GTK editor, clicked it, entered “venue confirmed for friday” and inspected a fresh capture. Independent readback found those exact 26 characters in the target and all 240 simulated foreground characters in the other editor. The foreground editor retained keyboard focus throughout the edit. The video includes the GNOME window picker and both editors. A separate scripted run verified the edit with 39 foreground characters. [Watch the full model run](../recordings/mutter-already-open-gtk-codex.mp4)

Apply the trial patch to a clean Mutter 48.7 source checkout and build libmutter. Compile the small WindowTrial typelib against the matching Meta 16 GIR. The runner bind-mounts the rebuilt library over the system copy only inside the private GNOME Shell process's mount namespace. It loads the trial picker and test driver into a disposable Shell session.

```sh
patch -d "$MUTTER_SOURCE" -p1 < native/mutter-window-control/mutter-48.7.patch
meson setup "$MUTTER_BUILD" "$MUTTER_SOURCE" --prefix=/usr -Dtests=disabled -Dintrospection=false
ninja -C "$MUTTER_BUILD" src/libmutter-16.so.0.0.0
mkdir -p build/mutter-trial
gi-compile-repository --includedir=/usr/lib/x86_64-linux-gnu/mutter-16 \
  -o build/mutter-trial/WindowTrial-1.0.typelib native/mutter-window-control/WindowTrial-1.0.gir
MUTTER_BUILD="$MUTTER_BUILD" tests/compositor-seat/run-gnome.sh
```

Both runners accept `COMPOSITOR_SIGNED_IN=1` for the signed-in model and `COMPOSITOR_ELECTRON=/absolute/path/to/electron` to select the Electron fixture. The Electron test defaults to the routed backend. Set `COMPOSITOR_ELECTRON_MODE=refusal` only when exercising the historical second-seat backend. For the released editor test set `COMPOSITOR_VSCODE_BIN` to a VS Code executable and pass `--vscode` to the runner. The two-field fixture used Electron 37.2.3. The agent receives only the selected window image. The independent monitor recording includes the synthetic foreground document.
