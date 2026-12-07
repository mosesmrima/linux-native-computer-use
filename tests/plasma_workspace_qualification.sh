#!/bin/bash
# Boot Debian's Plasma session in private namespaces using a staged package.
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    if (( $# < 3 )); then
        echo "Usage: $0 PACKAGE.deb PLASMA_DISTRO_ROOT TEST_SDK_ROOT [EXTRA_ROOT ...]" >&2
        exit 2
    fi
    script=$(realpath "$0")
    package=$(realpath "$1")
    distro=$(realpath "$2")
    shift 2
    lab=$(mktemp -d)
    trap 'rm -rf -- "$lab"' EXIT
    mkdir -m 700 "$lab/run"
    dpkg-deb -x "$package" "$lab/package"
    layers=(--overlay-src /usr)
    for prefix in "$@"; do layers+=(--overlay-src "$(realpath "$prefix")/usr"); done
    layers+=(--overlay-src "$distro/usr" --overlay-src "$lab/package/usr" --ro-overlay /usr)
    timeout --kill-after=3s 135s bwrap --unshare-all --die-with-parent --ro-bind / / --proc /proc --dev /dev \
        --tmpfs /tmp --tmpfs /run --tmpfs /home --tmpfs /mnt --bind "$lab/run" /mnt/run \
        --ro-bind "$script" /mnt/probe --overlay-src /etc/xdg --overlay-src "$distro/etc/xdg" --ro-overlay /etc/xdg \
        "${layers[@]}" --clearenv --setenv HOME /mnt/run --setenv XDG_RUNTIME_DIR /mnt/run/runtime \
        --setenv XDG_CONFIG_HOME /mnt/run/config --setenv XDG_CACHE_HOME /mnt/run/cache --setenv XDG_CONFIG_DIRS /etc/xdg \
        --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv XDG_CURRENT_DESKTOP KDE --setenv KDE_FULL_SESSION true \
        --setenv KDE_SESSION_VERSION 6 --setenv XDG_SESSION_TYPE wayland --setenv QT_QUICK_BACKEND software \
        --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv USER "$(id -un)" --chdir /mnt/run -- dbus-run-session -- /mnt/probe --inside
    exit
fi
[[ $HOME == /mnt/run && $XDG_RUNTIME_DIR == /mnt/run/runtime ]]
umask 077
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME"
kwriteconfig6 --file startkderc --group General --key systemdBoot false
kwriteconfig6 --file ksplashrc --group KSplash --key Engine none
kwriteconfig6 --file kwinrc --group Plugins --key windowcontroltrialEnabled --type bool true
Xvfb :43 -screen 0 1152x780x24 -nolisten tcp >"$HOME/x.log" 2>&1 &
export DISPLAY=:43
for i in {1..60}; do xdpyinfo >/dev/null 2>&1 && break; sleep .15; done
export NATIVE_WINDOW_CONTROL=1
export LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu/native-window-control/kde
export QT_PLUGIN_PATH=/usr/lib/x86_64-linux-gnu/native-window-control/kde/plugins
/usr/bin/startplasma-wayland >"$HOME/plasma.log" 2>&1 &
pc=$!
gdbus wait --session --timeout 28 org.kde.KWin
if ! gdbus wait --session --timeout 30 org.kde.plasmashell; then tail -30 "$HOME/plasma.log"; exit 1; fi
gdbus wait --session --timeout 12 org.kde.KWin
gdbus wait --session --timeout 12 org.kde.ksmserver
state=$(gdbus call --session --dest org.kde.KWin --object-path /WindowControlTrial --method org.example.KWin.WindowControlTrial.State)
[[ $state == "('closed',)" ]]
/usr/bin/python3 - <<'CHECK'
import json, re, time
from gi.repository import Gio
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
end = time.monotonic() + 45
while time.monotonic() < end:
    result = bus.call_sync("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell",
                           "dumpCurrentLayoutJS", None, None, Gio.DBusCallFlags.NONE, 5000, None)
    raw = bytes(result.unpack()[0]).decode().strip()
    layout = json.loads(re.search(r"var layout = (\{.*?\})\s*;", raw, re.S)[1])
    if layout["desktops"] and layout["panels"]:
        print("Live Plasma layout:", len(layout["desktops"]), "desktop(s),", len(layout["panels"]), "panel(s)")
        break
    time.sleep(.5)
else:
    raise RuntimeError("Plasma exposed no desktop containment")
CHECK
kill -0 "$pc"
echo 'PASS: startplasma-wayland started KWin, session management, the Plasma shell with a desktop layout and the pre-consent backend'
