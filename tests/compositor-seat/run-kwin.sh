#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
if [[ $# == 1 && $1 == --vscode ]]; then
    export COMPOSITOR_TRIAL_CASE=vscode
elif [[ $# != 0 ]]; then
    echo "Usage: $0 [--vscode]" >&2; exit 2
fi
if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    : "${COMPOSITOR_VSCODE_BIN:?Set COMPOSITOR_VSCODE_BIN to the released editor executable}"
    export COMPOSITOR_SIGNED_IN=1 COMPOSITOR_CODEX_WINDOW="${COMPOSITOR_CODEX_WINDOW:-$HOME/.local/bin/codex-window}"
fi
lab=$(mktemp -d)
mkdir -m 700 "$lab"/{runtime,config,cache,state,data}
export XDG_RUNTIME_DIR="$lab/runtime" XDG_CONFIG_HOME="$lab/config" XDG_STATE_HOME="$lab/state" XDG_CACHE_HOME="$lab/cache" XDG_DATA_HOME="$lab/data"
export QT_PLUGIN_PATH="${KWIN_TRIAL_PLUGIN_DIR:-$PWD/build/compositor-seat}${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}"
export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE WAYLAND_DISPLAY=wayland-kde-lab GDK_BACKEND=wayland GSK_RENDERER=cairo GTK_A11Y=none
unset DISPLAY SESSION_MANAGER AT_SPI_BUS_ADDRESS
echo "Private test files and recording in $lab"
timeout --kill-after=5s 270s dbus-run-session -- bash -eu tests/compositor-seat/kwin-session.sh "$lab" >"$lab/session.log" 2>&1 || {
    tail -n 20 "$lab/host.log" "$lab/session.log" >&2
    exit 1
}
grep '^PASS:' "$lab/session.log"
