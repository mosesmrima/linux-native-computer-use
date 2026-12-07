"""Boot a fresh, headless Wayland compositor from resolved user service settings."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from gi.repository import Gio, GLib

INTERFACES = {"gnome": ("org.gnome.Shell", "org.example.Mutter.WindowControlTrial"),
              "kde": ("org.kde.KWin", "org.example.KWin.WindowControlTrial")}


def fresh_login(lab, desktop, environment, enabled):
    with tempfile.TemporaryDirectory(prefix=f"{desktop}-login-", dir=lab) as session:
        env = {**os.environ, "XDG_RUNTIME_DIR": session, "WAYLAND_DISPLAY": "wayland-login-check",
               "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": desktop.upper(),
               "XDG_DATA_DIRS": f"{lab}/root/usr/share:/usr/local/share:/usr/share",
               "GVFS_DISABLE_FUSE": "1", "GIO_USE_VFS": "local", "GSK_RENDERER": "cairo"}
        for name in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_STARTER_ADDRESS", "DBUS_STARTER_BUS_TYPE",
                     "NATIVE_WINDOW_CONTROL", "NATIVE_WINDOW_CONTROL_TRIAL", "LD_LIBRARY_PATH",
                     "GI_TYPELIB_PATH", "QT_PLUGIN_PATH", "SYSTEMD_UNIT_PATH"):
            env.pop(name, None)
        for setting in environment:
            key, value = setting.split("=", 1)
            # The disposable dpkg root is the relocated /usr for the private login.
            env[key] = value.replace("/usr/lib/x86_64-linux-gnu/native-window-control/",
                                     f"{lab}/root/usr/lib/x86_64-linux-gnu/native-window-control/")
        if desktop == "kde" and os.environ.get("WINDOW_QUAL_KDE_USR"):
            prefix = Path(os.environ["WINDOW_QUAL_KDE_USR"])
            lib = prefix / "lib/x86_64-linux-gnu"
            for key, standard in (("LD_LIBRARY_PATH", lib), ("QT_PLUGIN_PATH", lib / "qt6/plugins")):
                env[key] = os.pathsep.join(path for path in (env.get(key), str(standard)) if path)
            env["QML2_IMPORT_PATH"] = str(lib / "qt6/qml")
            env["XDG_DATA_DIRS"] += ":" + str(prefix / "share")
            env["PATH"] = f"{prefix}/bin:" + env["PATH"]
        result = subprocess.run(["dbus-run-session", "--", sys.executable, __file__, desktop,
                                 str(lab), str(int(enabled))], env=env, capture_output=True,
                                text=True, timeout=75)
        if result.returncode:
            raise RuntimeError(f"Fresh {desktop} login failed: {(result.stdout + result.stderr)[-1700:]}")
        print(result.stdout.strip(), flush=True)


def check(desktop, lab, enabled):
    run = Path(os.environ["XDG_RUNTIME_DIR"])
    if run.parent != lab or os.environ["WAYLAND_DISPLAY"] != "wayland-login-check":
        raise RuntimeError("Private desktop required")
    name, interface = INTERFACES[desktop]
    service = (["gnome-shell", "--wayland", "--headless", "--no-x11", "--virtual-monitor=960x640",
                "--wayland-display=wayland-login-check", "--sm-disable"] if desktop == "gnome" else
               ["kwin_wayland", "--virtual", "--no-lockscreen", "--no-global-shortcuts",
                "--no-kactivities", "--width", "960", "--height", "640", "--socket", "wayland-login-check"])
    children = []
    log = (run / "compositor.log").open("w+")
    try:
        if desktop == "gnome":
            children.append(subprocess.Popen(["pipewire"], stdout=log, stderr=log))
        children.append(subprocess.Popen(service, stdout=log, stderr=log))
        compositor = children[-1]
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        def call(dest, path, iface, method, params=None):
            return bus.call_sync(dest, path, iface, method, params, None,
                                 Gio.DBusCallFlags.NO_AUTO_START, 3000, None).unpack()
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            if compositor.poll() is not None:
                raise RuntimeError(f"Compositor exited {compositor.returncode}")
            try:
                owner, = call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "GetConnectionUnixProcessID", GLib.Variant("(s)", (name,)))
                if owner == compositor.pid and (run / "wayland-login-check").is_socket():
                    # Observe readiness independently from the window control plugin.
                    if desktop == "gnome":
                        call(name, "/org/gnome/Shell", "org.freedesktop.DBus.Properties", "GetAll",
                             GLib.Variant("(s)", ("org.gnome.Shell",)))
                        if "GNOME Shell started" not in (run / "compositor.log").read_text(errors="replace"):
                            time.sleep(.15)
                            continue
                    else:
                        call(name, "/Plugins", "org.freedesktop.DBus.Properties", "Get",
                             GLib.Variant("(ss)", ("org.kde.KWin.Plugins", "LoadedPlugins")))
                    try:
                        state = call(name, "/WindowControlTrial", interface, "State")
                        if not enabled:
                            raise RuntimeError("Rolled-back login still exported window control")
                        if state == ("closed",) and call(name, "/WindowControlTrial", interface, "Capture") == ({},):
                            break
                    except GLib.Error as e:
                        if not enabled and Gio.DBusError.get_remote_error(e) in {
                                "org.freedesktop.DBus.Error.UnknownObject", "org.freedesktop.DBus.Error.UnknownMethod",
                                "org.freedesktop.DBus.Error.UnknownInterface"}:
                            break
            except GLib.Error:
                pass
            time.sleep(.15)
        else:
            raise TimeoutError("Expected compositor endpoint state never appeared")
        maps = Path(f"/proc/{compositor.pid}/maps").read_text()
        lib = "libmutter-16.so.0" if desktop == "gnome" else "libkwin.so.6"
        expected = f"{lab}/root/usr/lib/x86_64-linux-gnu/native-window-control/{desktop}/{lib}"
        if (expected in maps) != enabled:
            raise RuntimeError("Unexpected compositor library loaded")
        if desktop == "kde" and (f"{lab}/root/usr/lib/x86_64-linux-gnu/native-window-control/kde/plugins/" in maps) != enabled:
            raise RuntimeError("Unexpected KWin picker mapping")
        print(f"PASS: {desktop} fresh Wayland login verified " +
              ("packaged library and empty pre-consent grant" if enabled else "stock library and absent control endpoint"))
    except BaseException:
        log.flush()
        print((run / "compositor.log").read_text(errors="replace")[-1300:], file=sys.stderr)
        raise
    finally:
        for process in reversed(children):
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        log.close()


if __name__ == "__main__":
    check(sys.argv[1], Path(sys.argv[2]), bool(int(sys.argv[3])))
