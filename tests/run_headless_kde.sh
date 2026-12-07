#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
state=$(mktemp -d)
trap 'rm -rf "$state"' EXIT
mkdir -m 700 "$state/runtime" "$state/config" "$state/cache" "$state/data" "$state/state"
export XDG_RUNTIME_DIR="$state/runtime" XDG_CONFIG_HOME="$state/config"
export XDG_CACHE_HOME="$state/cache" XDG_DATA_HOME="$state/data"
export XDG_STATE_HOME="$state/state"
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=wayland WAYLAND_DISPLAY=wayland-kde-lab
export GSETTINGS_BACKEND=memory GDK_BACKEND=wayland GTK_A11Y=atspi
export QT_QPA_PLATFORM=wayland QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
export GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 PIPEWIRE_RUNTIME_DIR="$XDG_RUNTIME_DIR"
export PIPEWIRE_REMOTE=pipewire-0 PYTHONPATH=.
unset DISPLAY XAUTHORITY SESSION_MANAGER AT_SPI_BUS_ADDRESS

mkdir -p "$XDG_CONFIG_HOME/xdg-desktop-portal"
cat >"$XDG_CONFIG_HOME/xdg-desktop-portal/kde-portals.conf" <<'CONFIG'
[preferred]
default=kde;
org.freedesktop.impl.portal.RemoteDesktop=kde;
org.freedesktop.impl.portal.ScreenCast=kde;
CONFIG

lab_timeout=90s
if test -n "${DESKTOP_CONTROL_TEST_KDE_VISUAL_RECORD:-}${DESKTOP_CONTROL_TEST_KDE_MODEL_RECORD:-}"; then lab_timeout=220s; fi
timeout --kill-after=3s "$lab_timeout" dbus-run-session -- sh -eu -c '
    pipewire >"$1/pipewire.log" 2>&1 &
    pipewire_pid=$!
    for attempt in $(seq 1 40); do
        if test -S "$PIPEWIRE_RUNTIME_DIR/$PIPEWIRE_REMOTE"; then break; fi
        sleep 0.1
    done
    if ! test -S "$PIPEWIRE_RUNTIME_DIR/$PIPEWIRE_REMOTE"; then
        cat "$1/pipewire.log" >&2
        kill "$pipewire_pid" 2>/dev/null || :
        exit 1
    fi
    wireplumber --profile=policy >"$1/wireplumber.log" 2>&1 &
    policy_pid=$!
    geometry=""
    if test -n "${DESKTOP_CONTROL_TEST_KDE_VISUAL_RECORD:-}${DESKTOP_CONTROL_TEST_KDE_MODEL_RECORD:-}"; then geometry="--width 1280 --height 720"; fi
    kwin_wayland $geometry --virtual --no-lockscreen --no-global-shortcuts --no-kactivities \
        --socket "$WAYLAND_DISPLAY" >"$1/kwin.log" 2>&1 &
    kwin_pid=$!
    trap '\''kill "$kwin_pid" "$policy_pid" "$pipewire_pid" 2>/dev/null || :
          wait 2>/dev/null || :'\'' EXIT
    for attempt in $(seq 1 80); do
        if test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"; then break; fi
        kill -0 "$kwin_pid" 2>/dev/null || break
        sleep 0.1
    done
    if ! test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"; then
        cat "$1/kwin.log" >&2
        exit 1
    fi
    gdbus call --session --timeout 15 --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.StartServiceByName org.freedesktop.portal.Desktop 0 >/dev/null
    python3 -m desktop_control probe
    python3 tests/portal_session_init_smoke.py
    if test -n "${DESKTOP_CONTROL_TEST_KDE_MODEL_RECORD:-}"; then
        /usr/bin/python3 tests/kde_qt_model_smoke.py "$1" "$kwin_pid"
    fi
    if test -n "${DESKTOP_CONTROL_TEST_KDE_VISUAL_RECORD:-}"; then
        /usr/bin/python3 tests/kde_qt_surface_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_VERCEL_BACKGROUND:-0}" = 1; then
        /usr/bin/python3 tests/kde_vercel_background_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_WINDOW_CAPTURE:-0}" = 1; then
        python3 tests/portal_capture_scope_smoke.py "$1" "$kwin_pid"
    fi
    if test -n "${DESKTOP_CONTROL_QT_TWIN_FIXTURE:-}"; then
        /usr/bin/python3 tests/qt_twin_scope_smoke.py "$1" "$kwin_pid" "$DESKTOP_CONTROL_QT_TWIN_FIXTURE"
    fi
    if test "${DESKTOP_CONTROL_TEST_KDE_REMOTE:-0}" = 1; then
        python3 tests/kde_portal_remote_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_REVOKE:-0}" != 0; then
        /usr/bin/python3 tests/portal_revocation_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_POINTER:-0}" = 1; then
        /usr/bin/python3 tests/portal_pointer_smoke.py "$1" "$kwin_pid"
    fi
    if test -n "${DESKTOP_CONTROL_TEST_FEATHERPAD:-}"; then
        /usr/bin/python3 tests/qt_editor_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_CODEX_WINDOW:-0}" = 1; then
        /usr/bin/python3 tests/codex_window_smoke.py "$1" "$kwin_pid"
        /usr/bin/python3 tests/codex_window_monitor_smoke.py "$1" "$kwin_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_SEMANTIC_WINDOW:-0}" = 1; then
        python3 tests/semantic_window_smoke.py "$1" "$kwin_pid"
    fi
' sh "$state" >"$state/test.log" 2>&1 || {
    tail -42 "$state/test.log" >&2
    tail -20 "$state/kwin.log" >&2
    tail -n 12 "$state/pipewire.log" "$state/wireplumber.log" >&2
    exit 1
}
sed -n '/^{/,/^}/p; /^PASS:/p; /^MEASURED:/p' "$state/test.log"
