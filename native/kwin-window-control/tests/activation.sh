#!/bin/bash
# Run each activation case in a new private KWin process and session bus.
set -eu
if [[ ${1:-} != --session ]]; then
    case_file=$(realpath "$0")
    for mode in default configured opt-in; do
        lab=$(mktemp -d)
        mkdir -m 700 "$lab"/{runtime,config,state,cache,data}
        if [[ $mode != default ]]; then
            printf '[Plugins]\nwindowcontroltrialEnabled=true\n' >"$lab/config/kwinrc"
        fi
        env -u DISPLAY -u SESSION_MANAGER -u AT_SPI_BUS_ADDRESS -u NATIVE_WINDOW_CONTROL_TRIAL -u NATIVE_WINDOW_CONTROL \
            XDG_RUNTIME_DIR="$lab/runtime" XDG_CONFIG_HOME="$lab/config" XDG_STATE_HOME="$lab/state" \
            XDG_CACHE_HOME="$lab/cache" XDG_DATA_HOME="$lab/data" XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=wayland \
            WAYLAND_DISPLAY=wayland-kde-activation QT_PLUGIN_PATH="${KWIN_TRIAL_PLUGIN_DIR:?provide the routed plugin directory}${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}" \
            timeout --kill-after=3s 35s dbus-run-session -- bash "$case_file" --session "$mode" "$lab" >"$lab/result" 2>&1 || {
                cat "$lab/result" >&2; exit 1;
            }
        grep '^PASS:' "$lab/result"
    done
    exit 0
fi
mode=$2; lab=$3
[[ $XDG_RUNTIME_DIR == "$lab/runtime" && $WAYLAND_DISPLAY == wayland-kde-activation && -f ${KWIN_TRIAL_LIBRARY_DIR:?provide the matching KWin library directory}/libkwin.so.6 ]]
kwin_env=("LD_LIBRARY_PATH=$KWIN_TRIAL_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
if [[ $mode == opt-in ]]; then kwin_env+=(NATIVE_WINDOW_CONTROL=1); fi
env "${kwin_env[@]}" "${KWIN_BIN:-kwin_wayland}" --virtual --no-lockscreen --no-global-shortcuts \
    --no-kactivities --width 640 --height 400 --socket "$WAYLAND_DISPLAY" >"$lab/kwin.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || :; wait "$pid" 2>/dev/null || :' EXIT
gdbus wait --session --timeout 15 org.kde.KWin
plugins() { gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.freedesktop.DBus.Properties.Get org.kde.KWin.Plugins "$1"; }
state() { gdbus call --session --dest org.kde.KWin --object-path /WindowControlTrial --method org.example.KWin.WindowControlTrial.State; }
plugins AvailablePlugins | grep -q windowcontroltrial
if [[ $mode == opt-in ]]; then
    plugins LoadedPlugins | grep -q windowcontroltrial
    [[ $(state) == "('closed',)" ]]
    echo "PASS: configured and opted-in compositor loaded the routed provider with no active grant"
else
    if plugins LoadedPlugins | grep -q windowcontroltrial; then exit 1; fi
    gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.LoadPlugin windowcontroltrial >/dev/null 2>&1 || true
    if plugins LoadedPlugins | grep -q windowcontroltrial || state > /dev/null 2>&1; then exit 1; fi
    echo "PASS: $mode compositor exposed no provider, including after an explicit plugin load"
fi
