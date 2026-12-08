# KWin 6.6.4 port (Fedora 42)

Fedora 42's final KWin update is `kwin-6.6.4-2.fc42`. The pinned KWin 6.3.6 patch and plugin in
[`../kwin-window-control`](../kwin-window-control) stay byte-for-byte unchanged for the qualified
Debian 13 package. This directory holds the port:

- `kwin-6.6.4.patch` is the 6.3.6 compositor patch rebased onto KWin 6.6.4. Apply it with
  `patch -p1 --fuzz=0` after Fedora's own patches (the Fedora spec has none). Two changes were
  needed beyond the rebase:
  - KWin 6.6 replaced wlroots data control with `ext_data_control_v1` and wraps received file
    descriptors in `FileDescriptor`. The clipboard and primary-selection receive guards now close
    the descriptor before KWin wraps it. A client bound to `ext_data_control_manager_v1` or
    `ext_data_control_device_v1` is treated as privileged and cannot be granted, like the
    wlroots interfaces were.
  - `SeatInterface::notifyTouchDown` now tracks `touchPoints` instead of `globalTouch`.
- `plugin-6.6.4.patch` ports the plugin in `../kwin-window-control` (apply it with `-p1` inside a
  copy of that directory):
  - `ScreenLockerWatcher` is gone. The plugin uses `WaylandServer::isScreenLocked()`, which covers
    both locking and locked states, and ends the grant on `lockStateChanged`.
  - `OpenGlContext` is now `EglContext`, `RenderViewport` takes an explicit render offset,
    `ItemRenderer::renderItem` takes a `Region` and two filters, and the surface item exposes its
    buffer and texture directly instead of a pixmap.
  - Window and surface geometry use KWin's own `RectF` and `Region` types.
  - `SeatInterface::notifyKeyboardKey` requires a serial. Each event uses the display's next one.
  - The `windowseatprobe` test module is not built.

Status: experimental. The build in `.github/workflows/compositor-fedora.yml` compiles both against
the Fedora sources. A real Plasma login on Fedora 42 has not been checked yet.

Fedora installs `kwin_wayland` with `cap_sys_nice`. The dynamic loader ignores `LD_LIBRARY_PATH` for
binaries with file capabilities, so the private `libkwin` would never load. The Fedora package
therefore ships its own copy of the patched `kwin_wayland`, without that capability, in the private
directory. The session drop-in puts that directory first on `PATH` so `kwin_wayland_wrapper`
starts it. This copy cannot raise its own scheduling priority, which the stock binary does.
