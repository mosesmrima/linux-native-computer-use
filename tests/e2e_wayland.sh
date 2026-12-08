#!/bin/bash
# End-to-end test of linux-window on GNOME Wayland (Wayland counterpart of tests/e2e_linux_window.sh).
#
#   tests/e2e_wayland.sh [ARG...]           run tests/e2e_wayland.py (ARGs go to it) in a disposable
#                                           headless GNOME Wayland desktop
#   tests/e2e_wayland.sh --run CMD [ARG...] run any command in that desktop instead (debugging)
#
# The desktop is private: its own D-Bus session bus (so its own AT-SPI bus, xdg-desktop-portal and
# xdg-desktop-portal-gnome), PipeWire + WirePlumber, `gnome-shell --headless` with a virtual monitor,
# and a temporary HOME/XDG_* tree (GSettings in a private keyfile). Nothing reads or changes the
# caller's desktop or settings, and everything is torn down on exit. LW_WAYLAND_KEEP_LOGS=DIR keeps
# the logs and screenshots. Needs gnome-shell, pipewire, wireplumber, xdg-desktop-portal(-gnome),
# gnome-calculator and PyGObject (GTK 4). Set DESKTOP_CONTROL_AGENT_DESKTOP to test the default Vercel
# adapter; without it the driver falls back to --accessibility atspi. See docs/wayland.md.
set -euo pipefail

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
python=${PYTHON:-/usr/bin/python3}
timeout_seconds=${LW_WAYLAND_TIMEOUT:-420}

if [ "${LW_WAYLAND_INNER:-0}" != 1 ]; then
    for tool in gnome-shell pipewire wireplumber dbus-run-session gnome-calculator gdbus; do
        command -v "$tool" >/dev/null || { echo "e2e-wayland: $tool is required" >&2; exit 1; }
    done
    if [ ! -x /usr/libexec/xdg-desktop-portal ] || [ ! -x /usr/libexec/xdg-desktop-portal-gnome ]; then
        echo "e2e-wayland: NOTE xdg-desktop-portal(-gnome) not found; screenshot will be refused" >&2
    fi
    scratch=$(mktemp -d)
    cleanup() {
        # GTK and the portal may mount FUSE file systems under the private runtime directory.
        for mount in "$scratch/runtime/doc" "$scratch/runtime/gvfs"; do
            if findmnt --mountpoint "$mount" >/dev/null 2>&1; then fusermount3 -uz "$mount" 2>/dev/null || :; fi
        done
        if [ -n "${LW_WAYLAND_KEEP_LOGS:-}" ]; then
            mkdir -p "$LW_WAYLAND_KEEP_LOGS" && cp "$scratch"/*.log "$scratch"/*.png "$LW_WAYLAND_KEEP_LOGS"/ 2>/dev/null || :
        fi
        rm -rf --one-file-system -- "$scratch"
    }
    trap cleanup EXIT
    mkdir -m 700 "$scratch/home" "$scratch/runtime" "$scratch/config" "$scratch/cache" "$scratch/data" \
        "$scratch/state"
    status=0
    env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS \
        -u SESSION_MANAGER -u XAUTHORITY -u LINUX_WINDOW_SESSION -u PIPEWIRE_REMOTE \
        HOME="$scratch/home" XDG_RUNTIME_DIR="$scratch/runtime" XDG_CONFIG_HOME="$scratch/config" \
        XDG_CACHE_HOME="$scratch/cache" XDG_DATA_HOME="$scratch/data" XDG_STATE_HOME="$scratch/state" \
        XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_DESKTOP=gnome \
        WAYLAND_DISPLAY=wayland-desktop-control GDK_BACKEND=wayland GTK_A11Y=atspi NO_AT_BRIDGE=0 \
        GSETTINGS_BACKEND=keyfile GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 GSK_RENDERER=cairo \
        PIPEWIRE_RUNTIME_DIR="$scratch/runtime" LANG=C.UTF-8 LANGUAGE= LC_ALL= \
        LW_WAYLAND_INNER=1 LW_WAYLAND_SCRATCH="$scratch" \
        timeout --kill-after=5s "${timeout_seconds}s" dbus-run-session -- "$0" "$@" \
        2>"$scratch/session.log" || status=$?
    exit "$status"
fi

# Inside the private D-Bus session. The bus daemon logs every activation to standard error, which
# the caller sent to session.log; this script and its test report on standard output instead.
exec 2>&1
scratch=$LW_WAYLAND_SCRATCH
pids=()
stop_all() {
    for ((i = ${#pids[@]} - 1; i >= 0; i--)); do kill "${pids[i]}" 2>/dev/null || :; done
    wait 2>/dev/null || :
}
trap stop_all EXIT

# The test-only extension is the person's hands (switching windows, clicking in the portal dialog),
# which a headless shell has no other way to provide; it refuses to load outside this private desktop.
extension=lw-e2e-human@native-desktop-control
mkdir -p "$XDG_DATA_HOME/gnome-shell/extensions"
cp -r "$root/tests/$extension" "$XDG_DATA_HOME/gnome-shell/extensions/"
gsettings set org.gnome.shell enabled-extensions "['$extension']"
gsettings set org.gnome.shell disable-extension-version-validation true
# A first login shows GNOME's modal welcome dialog, whose grab keeps keyboard focus from every window.
gsettings set org.gnome.shell welcome-dialog-last-shown-version '999' 2>/dev/null || :

pipewire >"$scratch/pipewire.log" 2>&1 &
pids+=($!)
for _ in $(seq 1 50); do [ -S "$XDG_RUNTIME_DIR/pipewire-0" ] && break; sleep 0.1; done
[ -S "$XDG_RUNTIME_DIR/pipewire-0" ] || { tail -20 "$scratch/pipewire.log" >&2; exit 1; }
wireplumber >"$scratch/wireplumber.log" 2>&1 &
pids+=($!)

gnome-shell --wayland --headless --no-x11 --virtual-monitor=1280x800 --wayland-display="$WAYLAND_DISPLAY" \
    --sm-disable >"$scratch/shell.log" 2>&1 &
shell_pid=$!
pids+=("$shell_pid")
for _ in $(seq 1 150); do
    if [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] && grep -q "GNOME Shell started at" "$scratch/shell.log"; then
        break
    fi
    kill -0 "$shell_pid" 2>/dev/null || break
    sleep 0.2
done
if ! [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    echo "e2e-wayland: gnome-shell did not start" >&2
    tail -40 "$scratch/shell.log" >&2
    exit 1
fi
export LW_WAYLAND_SHELL_PID=$shell_pid
# Start the accessibility bus (D-Bus activated) before any application connects to it.
gdbus call --session --timeout 10 --dest org.a11y.Bus --object-path /org/a11y/bus \
    --method org.a11y.Bus.GetAddress >/dev/null
echo "e2e-wayland: headless GNOME Shell $(gnome-shell --version | awk '{print $3}') on $WAYLAND_DISPLAY"

status=0
if [ "${1:-}" = "--run" ]; then
    shift
    "$@" || status=$?
else
    "$python" "$root/tests/e2e_wayland.py" "$@" || status=$?
fi
if [ "$status" != 0 ]; then
    echo "e2e-wayland: failed ($status); last shell log lines:" >&2
    tail -15 "$scratch/shell.log" >&2
fi
exit "$status"
