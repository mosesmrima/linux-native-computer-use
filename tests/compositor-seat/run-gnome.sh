#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
if [[ $# == 1 && $1 == --host-stop ]]; then
    mode=host-stop
elif [[ $# == 1 && $1 == --vscode ]]; then
    mode=vscode
elif [[ $# == 0 ]]; then
    mode=turn
else
    echo "Usage: $0 [--host-stop|--vscode]" >&2
    exit 2
fi
lab=$(mktemp -d /tmp/mutter-scope.XXXXXXXX)
echo "Private test files and recording in $lab"
: "${MUTTER_BUILD:?Set MUTTER_BUILD to the absolute Meson build directory of the patched Mutter}"
mkdir -m 700 "$lab"/{runtime,config,cache,data,state}
export XDG_RUNTIME_DIR="$lab/runtime" XDG_CONFIG_HOME="$lab/config" XDG_STATE_HOME="$lab/state" XDG_CACHE_HOME="$lab/cache" XDG_DATA_HOME="$lab/data"
export GSETTINGS_BACKEND=keyfile NATIVE_WINDOW_CONTROL_TRIAL=1 DESKTOP_CONTROL_TEST_WINDOW_BINDING=1
export WAYLAND_DISPLAY=wayland-desktop-control GDK_BACKEND=wayland GTK_A11Y=atspi GSK_RENDERER=cairo XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland
unset NATIVE_WINDOW_CONTROL
case ${MUTTER_CONTROL_TEST_MODE:-trial} in
    trial) ;;
    opt-in|alternate-socket)
        unset NATIVE_WINDOW_CONTROL_TRIAL
        export NATIVE_WINDOW_CONTROL=1
        if [[ $MUTTER_CONTROL_TEST_MODE == alternate-socket ]]; then
            export WAYLAND_DISPLAY=wayland-opted-in
        fi ;;
    off) unset NATIVE_WINDOW_CONTROL_TRIAL ;;
    *) echo "Unknown compositor enablement test mode" >&2; exit 2 ;;
esac
export GVFS_DISABLE_FUSE=1 GIO_USE_VFS=local PIPEWIRE_RUNTIME_DIR="$lab/runtime" PIPEWIRE_REMOTE=pipewire-0 PYTHONPATH="$PWD:$PWD/tests"
unset DISPLAY SESSION_MANAGER AT_SPI_BUS_ADDRESS XAUTHORITY
shell_dir="$XDG_DATA_HOME/gnome-shell/extensions"
mkdir -p "$shell_dir"
cp -r native/mutter-window-control/window-trial@native-desktop-control "$shell_dir"
cp -r tests/gnome-window-binding@native-desktop-control "$shell_dir"
timeout --kill-after=5s 220s dbus-run-session -- bash -eu -c '
lab=$1
if [[ ${MUTTER_CONTROL_TEST_MODE:-trial} == alternate-socket ]]; then
    gsettings set org.gnome.shell enabled-extensions "['"'"'window-trial@native-desktop-control'"'"']"
else
    gsettings set org.gnome.shell enabled-extensions "['"'"'gnome-window-binding@native-desktop-control'"'"', '"'"'window-trial@native-desktop-control'"'"']"
fi
pipewire >"$lab/pw.log" 2>&1 &
pw=$!
for _ in $(seq 1 100); do
    test -S "$XDG_RUNTIME_DIR/pipewire-0" && break
    kill -0 "$pw" || { cat "$lab/pw.log"; exit 1; }
    sleep .05
done
wireplumber --profile=policy >"$lab/wp.log" 2>&1 &
wp=$!
b="$MUTTER_BUILD"
GI_TYPELIB_PATH="$PWD/build/mutter-trial:/usr/lib/x86_64-linux-gnu/mutter-16" bwrap --ro-bind / / --dev-bind /dev /dev --proc /proc --bind "$lab" "$lab" --ro-bind "$b/src/libmutter-16.so.0.0.0" "$(readlink -f /usr/lib/x86_64-linux-gnu/libmutter-16.so.0)" -- gnome-shell --wayland --headless --no-x11 --virtual-monitor=1280x800 --wayland-display="$WAYLAND_DISPLAY" --sm-disable >"$lab/shell.log" 2>&1 &
pid=$!
trap "kill $pid $wp $pw 2>/dev/null || :; wait 2>/dev/null || :" EXIT
for _ in $(seq 1 120); do if grep -q "GNOME Shell started" "$lab/shell.log"; then break; fi; kill -0 "$pid" || { tail "$lab/shell.log"; exit 1; }; sleep .15; done
if [[ ${MUTTER_CONTROL_TEST_MODE:-trial} != trial ]]; then
    /usr/bin/python3 tests/gnome_enablement.py "$lab" "$MUTTER_CONTROL_TEST_MODE"
fi
if [[ ${MUTTER_CONTROL_TEST_MODE:-trial} == off || ${MUTTER_CONTROL_TEST_MODE:-trial} == alternate-socket ]]; then
    exit 0
elif [[ $2 == vscode ]]; then
    /usr/bin/python3 tests/gnome_vscode_turn.py "$lab"
elif [[ $2 == host-stop ]]; then
    /usr/bin/python3 tests/compositor_stop_smoke.py "$lab"
elif [[ ${MUTTER_CONCURRENT_GRANTS_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_concurrent_grants.py run "$lab"
elif [[ ${MUTTER_WINDOW_OPERATIONS_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_window_operations.py run "$lab"
elif [[ ${MUTTER_LATENCY_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_window_latency.py run "$lab"
elif [[ ${MUTTER_PICKER_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_duplicate_picker.py run "$lab"
elif [[ ${MUTTER_CLIPBOARD_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_input_clipboard.py run "$lab"
elif [[ ${MUTTER_TAKEOVER_TEST:-0} == 1 ]]; then
    /usr/bin/python3 tests/gnome_input_takeover.py "$lab"
else
    /usr/bin/python3 tests/compositor-seat/gnome_turn.py "$lab" "$pid"
fi
' sh "$lab" "$mode" >"$lab/log" 2>&1 || {
    tail -20 "$lab/log" >&2
    exit 1
}
grep '^PASS:' "$lab/log"
