#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
test_dir=$(mktemp -d)
mkdir -m 700 "$test_dir/runtime" "$test_dir/config" "$test_dir/cache" "$test_dir/data" "$test_dir/state"
cleanup() {
    for mount in "$test_dir/runtime/doc" "$test_dir/runtime/gvfs"; do
        if findmnt --mountpoint "$mount" >/dev/null 2>&1; then
            fusermount3 -uz "$mount"
        fi
    done
    rm -rf --one-file-system "$test_dir"
}
trap cleanup EXIT
export XDG_RUNTIME_DIR="$test_dir/runtime" XDG_CONFIG_HOME="$test_dir/config"
export XDG_CACHE_HOME="$test_dir/cache" XDG_DATA_HOME="$test_dir/data"
export XDG_STATE_HOME="$test_dir/state"
export GSETTINGS_BACKEND=memory XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=GNOME
export WAYLAND_DISPLAY=wayland-desktop-control GDK_BACKEND=wayland GTK_A11Y=atspi
export GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 GSK_RENDERER=cairo
export DESKTOP_CONTROL_FULLSCREEN_FIXTURE=1
export DESKTOP_CONTROL_KEY_LOG="$test_dir/input-events.log"
export PIPEWIRE_RUNTIME_DIR="$XDG_RUNTIME_DIR" PIPEWIRE_REMOTE=pipewire-0
export PYTHONPATH=.
unset SESSION_MANAGER DISPLAY XAUTHORITY AT_SPI_BUS_ADDRESS

test_timeout=90s
if test "${DESKTOP_CONTROL_TEST_CONFIGURED_MODEL:-0}" = 1 || test -n "${DESKTOP_CONTROL_RECORD_TURN:-}" || test -n "${DESKTOP_CONTROL_QT_WINDOW_VIDEO:-}"; then test_timeout=240s; fi
timeout --kill-after=3s "$test_timeout" dbus-run-session -- sh -eu -c '
    if test "${DESKTOP_CONTROL_TEST_VERCEL_WINDOW:-0}" = 1; then export DESKTOP_CONTROL_TEST_WINDOW_BINDING=1; fi
    if test "${DESKTOP_CONTROL_TEST_WINDOW_BINDING:-0}" = 1 || test "${DESKTOP_CONTROL_TEST_CODEX_WINDOW:-0}" = 1 || test -n "${DESKTOP_CONTROL_TEST_FEATHERPAD:-}"; then
        export GSETTINGS_BACKEND=keyfile
        directory="$XDG_DATA_HOME/gnome-shell/extensions"
        mkdir -p "$directory"
        extension=gnome-window-binding@native-desktop-control
        cp -r "tests/$extension" "$directory/"
        gsettings set org.gnome.shell enabled-extensions "['\''$extension'\'']"
    fi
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
    monitor_size=1024x768
    if test -n "${DESKTOP_CONTROL_QT_WINDOW_VIDEO:-}"; then monitor_size=1280x800; fi
    gnome-shell --wayland --headless --no-x11 --virtual-monitor="$monitor_size" \
        --wayland-display="$WAYLAND_DISPLAY" --sm-disable >"$1/shell.log" 2>&1 &
    shell_pid=$!
    fixture_pid=""
    calculator_pid=""
    trap '\''test -z "$fixture_pid" || kill "$fixture_pid" 2>/dev/null || :
          test -z "$calculator_pid" || kill "$calculator_pid" 2>/dev/null || :
          kill "$shell_pid" "$policy_pid" "$pipewire_pid" 2>/dev/null || :
          wait 2>/dev/null || :'\'' EXIT
    for attempt in $(seq 1 100); do
        if test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" && grep -q "GNOME Shell started at" "$1/shell.log"; then break; fi
        kill -0 "$shell_pid" 2>/dev/null || break
        sleep 0.2
    done
    if ! test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"; then
        tail -40 "$1/shell.log" >&2
        exit 1
    fi
    gdbus call --session --timeout 8 --dest org.a11y.Bus \
        --object-path /org/a11y/bus --method org.a11y.Bus.GetAddress >/dev/null
    if test -n "${DESKTOP_CONTROL_QT_WINDOW_VIDEO:-}"; then
        if test "${DESKTOP_CONTROL_TEST_VISUAL_MODEL:-0}" = 1; then
            /usr/bin/python3 tests/qt_visual_model_smoke.py "$1" "$shell_pid" "$DESKTOP_CONTROL_QT_WINDOW_VIDEO"
        else
            /usr/bin/python3 tests/gnome_qt_surface_video.py "$1" "$shell_pid" "$DESKTOP_CONTROL_QT_WINDOW_VIDEO"
        fi
        exit
    fi
    if test "${DESKTOP_CONTROL_TEST_VERCEL_WINDOW:-0}" = 1; then
        /usr/bin/python3 tests/gnome_vercel_window_smoke.py "$1" "$shell_pid"
        exit
    fi
    if test -n "${DESKTOP_CONTROL_QT_TWIN_FIXTURE:-}"; then
        /usr/bin/python3 tests/qt_twin_scope_smoke.py "$1" "$shell_pid" "$DESKTOP_CONTROL_QT_TWIN_FIXTURE"
    fi
    if test "${DESKTOP_CONTROL_TEST_COEXISTENCE:-0}" = 1; then
        gnome-calculator --mode basic >"$1/calculator.log" 2>&1 &
        calculator_pid=$!
        export DESKTOP_CONTROL_TEST_CALCULATOR_PID="$calculator_pid"
        sleep 1.5
    fi
    /usr/bin/python3 tests/gtk_fixture.py >"$1/fixture.log" 2>&1 &
    fixture_pid=$!
    if ! /usr/bin/python3 tests/gnome_compositor_smoke.py "$1" "$fixture_pid"; then
        tail -40 "$1/fixture.log" >&2
        tail -40 "$1/shell.log" >&2
        tail -12 "$1/pipewire.log" >&2
        tail -12 "$1/wireplumber.log" >&2
        exit 1
    fi
    if test "${DESKTOP_CONTROL_TEST_POINTER:-0}" = 1 || test "${DESKTOP_CONTROL_TEST_REVOKE:-0}" != 0; then
        kill "$fixture_pid"
        wait "$fixture_pid" 2>/dev/null || :
        fixture_pid=""
    fi
    if test "${DESKTOP_CONTROL_TEST_REVOKE:-0}" != 0; then
        /usr/bin/python3 tests/portal_revocation_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_POINTER:-0}" = 1; then
        /usr/bin/python3 tests/portal_pointer_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_PORTAL_PROMPT:-0}" = 1; then
        /usr/bin/python3 tests/gnome_portal_prompt_smoke.py
    fi
    if test "${DESKTOP_CONTROL_TEST_PORTAL_RESTORE:-0}" = 1; then
        /usr/bin/python3 tests/gnome_portal_restore_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_WINDOW_CAPTURE:-0}" = 1; then
        /usr/bin/python3 tests/portal_capture_scope_smoke.py "$1" "$shell_pid"
    fi
    if test -n "${DESKTOP_CONTROL_TEST_FEATHERPAD:-}" || test "${DESKTOP_CONTROL_TEST_CODEX_WINDOW:-0}" = 1 ||
        test "${DESKTOP_CONTROL_TEST_SEMANTIC_WINDOW:-0}" = 1 ||
        test "${DESKTOP_CONTROL_TEST_WINDOW_BINDING:-0}" = 1; then
        if test -n "$fixture_pid"; then
            kill "$fixture_pid" 2>/dev/null || :
            wait "$fixture_pid" 2>/dev/null || :
            fixture_pid=""
        fi
    fi
    if test -n "${DESKTOP_CONTROL_RECORD_TURN:-}"; then
        /usr/bin/python3 tests/record_codex_edit.py "$1" "$shell_pid" "$DESKTOP_CONTROL_RECORD_TURN"
    elif test -n "${DESKTOP_CONTROL_TEST_FEATHERPAD:-}"; then
        /usr/bin/python3 tests/qt_editor_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_CONFIGURED_MODEL:-0}" = 1; then
        /usr/bin/python3 tests/codex_window_model_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_CODEX_WINDOW:-0}" = 1; then
        /usr/bin/python3 tests/codex_window_smoke.py "$1" "$shell_pid"
        /usr/bin/python3 tests/codex_window_monitor_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_SEMANTIC_WINDOW:-0}" = 1; then
        /usr/bin/python3 tests/semantic_window_smoke.py "$1" "$shell_pid"
    fi
    if test "${DESKTOP_CONTROL_TEST_WINDOW_BINDING:-0}" = 1; then
        if ! /usr/bin/python3 tests/semantic_window_smoke.py "$1" "$shell_pid" --bind-capture; then
            tail -40 "$1/shell.log" >&2
            exit 1
        fi
    fi
' sh "$test_dir" >"$test_dir/test.log" 2>&1 || { tail -60 "$test_dir/test.log" >&2; exit 1; }
sed -n '/^PASS:/p; /^MEASURED:/p' "$test_dir/test.log"
