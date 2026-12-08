#!/bin/bash
# End-to-end test of linux-window against a real GNOME Calculator (see tests/e2e_linux_window.py).
#
#   tests/e2e_linux_window.sh              use the current desktop session (X11 or Wayland)
#   tests/e2e_linux_window.sh --headless   start a private Xvfb + D-Bus + AT-SPI desktop (CI)
#
# Extra arguments go to the Python driver, e.g. --accessibility atspi. The default adapter is the
# bundled Vercel agent-desktop when DESKTOP_CONTROL_AGENT_DESKTOP (or agent-desktop on PATH) is set,
# otherwise the native AT-SPI adapter.
set -euo pipefail

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
python=${PYTHON:-/usr/bin/python3}
headless=0
if [ "${1:-}" = "--headless" ]; then
    headless=1
    shift
elif [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    headless=1
fi

if [ "$headless" = 0 ]; then
    exec "$python" "$root/tests/e2e_linux_window.py" "$@"
fi

if [ "${LW_E2E_INNER:-0}" != 1 ]; then
    for tool in Xvfb dbus-run-session gnome-calculator; do
        command -v "$tool" >/dev/null || { echo "e2e: $tool is required for --headless" >&2; exit 1; }
    done
    scratch=$(mktemp -d)
    cleanup() {
        # GTK may start xdg-desktop-portal, whose document store mounts FUSE under the runtime dir.
        for mount in "$scratch/runtime/doc" "$scratch/runtime/gvfs"; do
            if findmnt --mountpoint "$mount" >/dev/null 2>&1; then fusermount3 -uz "$mount" 2>/dev/null || :; fi
        done
        rm -rf --one-file-system -- "$scratch"
    }
    trap cleanup EXIT
    mkdir -m 700 "$scratch/runtime" "$scratch/config" "$scratch/cache" "$scratch/data"
    # A fresh login-like environment: nothing from the caller's desktop leaks in.
    env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS \
        -u SESSION_MANAGER -u XAUTHORITY -u LINUX_WINDOW_SESSION \
        XDG_RUNTIME_DIR="$scratch/runtime" XDG_CONFIG_HOME="$scratch/config" \
        XDG_CACHE_HOME="$scratch/cache" XDG_DATA_HOME="$scratch/data" \
        XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=GNOME GDK_BACKEND=x11 GTK_A11Y=atspi \
        GSETTINGS_BACKEND=memory NO_AT_BRIDGE=0 GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 LW_E2E_INNER=1 LW_E2E_SCRATCH="$scratch" \
        timeout --kill-after=5s 300s dbus-run-session -- "$0" --headless "$@"
    exit
fi

# Inside the private D-Bus session.
Xvfb -displayfd 3 -screen 0 1280x800x24 -nolisten tcp 3>"$LW_E2E_SCRATCH/display" \
    2>"$LW_E2E_SCRATCH/xvfb.log" &
xvfb=$!
trap 'kill "$xvfb" 2>/dev/null || :; wait 2>/dev/null || :' EXIT
for _ in $(seq 1 100); do
    [ -s "$LW_E2E_SCRATCH/display" ] && break
    kill -0 "$xvfb" 2>/dev/null || { cat "$LW_E2E_SCRATCH/xvfb.log" >&2; exit 1; }
    sleep 0.1
done
DISPLAY=":$(head -1 "$LW_E2E_SCRATCH/display")"
export DISPLAY
# agent-desktop proves each window's native (EWMH) type, which needs a window manager; any light one works.
wm=${LW_E2E_WM:-openbox}
if command -v "$wm" >/dev/null; then
    "$wm" >"$LW_E2E_SCRATCH/wm.log" 2>&1 &
    wm_pid=$!
    trap 'kill "$wm_pid" "$xvfb" 2>/dev/null || :; wait 2>/dev/null || :' EXIT
    for _ in $(seq 1 50); do
        xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q 'window id' && break
        sleep 0.1
    done
else
    echo "e2e: no $wm window manager; the Vercel adapter cannot prove window types without one" >&2
fi
# Start the accessibility bus (at-spi-bus-launcher is D-Bus activated) before any app connects.
gdbus call --session --timeout 10 --dest org.a11y.Bus --object-path /org/a11y/bus \
    --method org.a11y.Bus.GetAddress >/dev/null
echo "e2e: headless desktop on $DISPLAY with a private session bus"
"$python" "$root/tests/e2e_linux_window.py" "$@"
