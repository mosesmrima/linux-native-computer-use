# Publish the GTK accessibility root on its Wayland surface

GTK 4.24.1 publishes the AT-SPI bus name and top-level object path on the window's own gtk-shell v7 resource. This backport adds the same wire request to Debian GTK 4.18.6. The provider publishes the identity when its window registers on the accessibility bus and republishes it when the underlying Wayland surface is recreated. GNOME and KDE verify this identity after the operator selects a window. Older clients continue to support pixel control when the compositor can route their input.

[Upstream GTK protocol](https://github.com/GNOME/gtk/blob/4.24.1/gdk/wayland/protocol/gtk-shell.xml#L110-L113) · [Upstream GTK window publication](https://github.com/GNOME/gtk/blob/4.24.1/gtk/gtkapplication-wayland.c#L89-L112)

## Build against the Debian source

Use Debian's gtk4 4.18.6+ds-2 sources and matching build dependencies. Apply the patch in the unpacked distro source root. These commands build a private test library. The Debian desktop packages do not install a replacement GTK library.

```sh
patch -p1 < /path/to/native/gtk-window-identity/gtk-4.18.6.patch
meson setup build --prefix=/usr -Dbuild-testsuite=false -Dbuild-tests=false -Dbuild-demos=false
ninja -C build gtk/libgtk-4.so.1.1800.6
```

Set `GTK_V7_LIBRARY_DIR` to the absolute `build/gtk` directory when running the GNOME window operations or the KWin scoped operations test. Each runner sets the library search path only for its fixture application. Those apps open their windows before the picker grants access. Set `DESKTOP_CONTROL_AGENT_DESKTOP` to the installed, pinned Vercel executable to exercise both the Vercel tree adapter and compositor input in the same grant.
