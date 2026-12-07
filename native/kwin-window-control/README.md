# KWin window input trial

This component has a compositor patch for KWin 6.3.6 and a native KWin plugin. The patch gives normal Wayland keyboard and pointer bindings created after the plugin starts a per-connection input context. Ordinary input continues through KWin’s desktop focus rules. The selected connection can receive events from its private context while a different connection receives physical input. Each resource keeps its original ID and clients see the ordinary seat in the registry.

The native picker displays the requesting process ID obtained from the session bus and pins a window and its mapped root surface. Capture and input check the caller’s D-Bus identity. The first capture acquires input ownership only after the physical keyboard and pointer have left that connection, and its keyboard was bound through the updated path. Capture works on a keyboard-only seat. Click checks for a bound pointer on that exact connection, and typing requires a successful click. Move the real pointer into the controlled app or focus another window of that connection to end the grant. The controller also ends it on window closure, unmap, lock, operator Stop or caller disconnect. A new interaction requires another picker selection.

The logical input context has its own focus, modifiers, pointer and button state. Typing resolves printable ASCII through a private US keymap. Shift applies to the selected connection, and the compositor releases it after the sequence. Handing input back restores the desktop keymap and repeat settings. During control, the compositor blocks clipboard and primary-selection transfers for that connection. It also limits requests that can use input serials to start a desktop action. Applications can retain data they legitimately received before a grant. The API operates on ordinary native Wayland xdg toplevels.

## Build and exercise

Apply the patch in a clean copy of the compositor source, keeping distro patches from the installed KWin package. Build the shared KWin library with matching distro options. Compile the plugin with the headers and the CMake package for that library. In a staged package, set `CMAKE_PREFIX_PATH` to the staged prefix. The default plugin build requires the routing API in the selected KWin headers. To reproduce the historic separate-seat baseline with unpatched KWin headers, explicitly configure with `-DALLOW_LEGACY_KWIN_SEAT=ON`.

From the project root, the following commands build the plugin and run the scripted Electron acceptance test in a disposable KWin session. Supply the matching KWin executable, runtime libraries and Qt plugin paths for the local build. The runner uses an isolated test account directory for the Electron fixture and independent application readback.

```sh
patch --directory="$KWIN_SOURCE" --strip=1 < native/kwin-window-control/kwin-6.3.6.patch
# Build and stage KWin using the distro configuration, then build the plugin.
cmake -S native/kwin-window-control -B build/kwin-routed -DCMAKE_PREFIX_PATH="$KWIN_PREFIX"
cmake --build build/kwin-routed
KWIN_TRIAL_PLUGIN_DIR="$PWD/build/kwin-routed" KWIN_BIN="$KWIN_BIN" \
  COMPOSITOR_ELECTRON="$ELECTRON_BIN" COMPOSITOR_ELECTRON_MODE=positive \
  tests/compositor-seat/run-kwin.sh
```

## Enable in a Plasma Wayland session

Package the patched KWin library for the same distro and version as the running compositor. Configure the plugin with the same installation prefix as KWin and the distro Qt plugin layout. For a Debian package, use `-DCMAKE_INSTALL_PREFIX=/usr -DKDE_INSTALL_USE_QT_SYS_PATHS=ON`. Install with `cmake --install build/kwin-routed`. A packager can set `DESTDIR` to stage the files. Set `windowcontroltrialEnabled=true` in the `[Plugins]` section of the user's `kwinrc`, and set `NATIVE_WINDOW_CONTROL=1` in the environment that starts **kwin_wayland**. The compositor reads those settings when it starts. Start the next Plasma Wayland session with that configuration before opening the applications to control. Each request still opens a fresh compositor picker and provides a visible Stop button. Windows whose input bindings predate activation require a new connection.

For a reversible deployment, remove the environment setting and the plugin configuration entry before starting a subsequent session. The plugin metadata defaults to disabled. Even an explicit plugin-load call requires the compositor opt-in. The legacy stock-header build accepts only the existing isolated trial settings.

Pixel capture reads the root shared-memory buffer or renders the exact root DMA-BUF surface item into a private OpenGL framebuffer. Both paths currently require an untransformed, unscaled root with no child subsurfaces, up to 4,194,304 pixels. The OpenGL path requires version 3 or later with a usable readback format. The scoped controller refuses visible transients and modal dialogs. Simultaneous human and agent input to two windows on the same single-focus client connection requires a handoff. The [compositor test report](../../docs/compositor-trial.md) records measured coverage.

The GPU acceptance test uses `es2gears_wayland` from Mesa demos, a native GTK foreground window, and the same compositor picker. It requires AT-SPI2, GTK 4, PyGObject with GdkPixbuf, a usable render node and an OpenGL compositor. The test checks the peer’s coverage and stacking order, confirms a 300×300 DMA-BUF allocation in the Wayland trace, and checks gear positions in the approved PNG. Run it with the configured `KWIN_BIN`, `KWIN_TRIAL_PLUGIN_DIR` and runtime environment.

```sh
native/kwin-window-control/tests/gpu-capture.sh
```

The deployment activation test uses a separate private compositor for each combination of settings, including an unconfigured default and an explicit plugin load without a compositor opt-in. With `KWIN_TRIAL_PLUGIN_DIR`, `KWIN_TRIAL_LIBRARY_DIR` and `KWIN_BIN` pointed at the routed build, run `native/kwin-window-control/tests/activation.sh`.

## Concurrent grants and native window operations

Each caller uses a distinct session-bus connection. Window choices are serialized. Once approved, callers can operate concurrently on windows belonging to separate Wayland client connections. A second picker omits every window sharing an already-reserved connection. Moving the physical pointer or keyboard focus to a controlled connection revokes that client's grant. The visible **Stop window control** button revokes all grants. The caller's own `Stop` revokes just its grant. The physical user can work in a third client during these operations.

`Scroll(frame, x, y, dx, dy)` accepts signed integer wheel notches from −10 to +10 on each axis. At least one axis must move. Scroll and click both consume the selected window’s latest frame token, check that the pixels still match, and resolve the pointer position against the same root surface. After a successful click, `Key` accepts Return, BackSpace, Tab, Escape, Left, Right, Up, Down, Home, End, Delete, Ctrl+a, Ctrl+z, Shift+Left and Shift+Right. Modifiers apply only to the grant’s input context. The application determines what each supported key does.

The plugin implements the GTK shell protocol in KWin 6.3.6. GTK publishes its window action group on the selected `wl_surface` through `gtk_surface1.set_dbus_properties`. `SemanticTarget` returns its unique session-bus owner and window object path. `WindowActions` offers enabled, parameterless actions exported on that specific window object. `ActivateWindowAction` rechecks the grant and action before submission. GTK shell version 7 adds `set_a11y_properties` for the unique accessibility-bus owner and AT-SPI object path returned by `AccessibleTarget`. The compositor checks each identity against the selected Wayland connection's OS process on the appropriate bus, and refuses ambiguous or changing identities. GTK 4.18.6 without the v7 backport supports window actions and returns an empty accessibility target. Applications without either GTK binding can still use supported pixel and input operations. A provider upgrade requires a compositor restart because existing Wayland clients retain their GTK protocol bindings. [GTK 4.24.1 protocol](https://github.com/GNOME/gtk/blob/4.24.1/gdk/wayland/protocol/gtk-shell.xml)

With the private Xvfb, xdotool, Qt accessibility, GTK and PyGObject test dependencies available, use the same routed runtime paths to run `native/kwin-window-control/tests/scoped-operations.sh`. It starts separate processes for two GTK targets and a foreground editor. Set `GTK_V7_LIBRARY_DIR` to a directory containing a GTK 4 shared library with the v7 publication change to also verify the exact AT-SPI root and route a semantic button click.
