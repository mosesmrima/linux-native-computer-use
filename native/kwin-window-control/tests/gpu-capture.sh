#!/bin/bash
set -eu
cd "$(dirname "$0")/../../.."
if [[ ${1:-} != --private-session ]]; then
    lab=$(mktemp -d)
    mkdir -m 700 "$lab"/{runtime,config,state,cache,data}
    export XDG_RUNTIME_DIR="$lab/runtime" XDG_CONFIG_HOME="$lab/config" XDG_STATE_HOME="$lab/state" XDG_CACHE_HOME="$lab/cache" XDG_DATA_HOME="$lab/data"
    export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=wayland WAYLAND_DISPLAY=wayland-kde-lab
    export GSETTINGS_BACKEND=keyfile QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 GTK_A11Y=atspi NO_AT_BRIDGE=0
    export NATIVE_WINDOW_CONTROL_TRIAL=1 QT_PLUGIN_PATH="${KWIN_TRIAL_PLUGIN_DIR:?provide the built KWin plugin directory}${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}"
    unset DISPLAY SESSION_MANAGER AT_SPI_BUS_ADDRESS
    echo "GPU test artifacts in $lab"
    exec timeout --kill-after=3s 75s dbus-run-session -- bash "${BASH_SOURCE[0]}" --private-session "$lab"
fi
lab=$2
[[ $lab == /tmp/* && $XDG_RUNTIME_DIR == "$lab/runtime" && $WAYLAND_DISPLAY == wayland-kde-lab ]]
export PYTHONPATH="$PWD:$PWD/tests"
gsettings set org.gnome.desktop.interface toolkit-accessibility true
kwin_env=()
if [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} ]]; then
    [[ $KWIN_TRIAL_LIBRARY_DIR == /* && -f $KWIN_TRIAL_LIBRARY_DIR/libkwin.so.6 ]]
    kwin_env=("LD_LIBRARY_PATH=$KWIN_TRIAL_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
fi
env "${kwin_env[@]}" "${KWIN_BIN:-kwin_wayland}" --virtual --no-lockscreen --no-global-shortcuts --no-kactivities \
    --width 1000 --height 700 --socket "$WAYLAND_DISPLAY" >"$lab/kwin.log" 2>&1 &
compositor=$!; procs=("$compositor")
trap 'kill "${procs[@]}" 2>/dev/null || :; wait 2>/dev/null || :' EXIT
gdbus wait --session --timeout 15 org.kde.KWin
gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.LoadPlugin windowcontroltrial
WAYLAND_DEBUG=client es2gears_wayland >"$lab/gears.log" 2>"$lab/gears.trace" &
procs+=("$!")
for _ in $(seq 1 100); do grep -q 'create_immed.*300, 300' "$lab/gears.trace" && break; sleep .1; done
grep -q 'create_immed.*300, 300' "$lab/gears.trace"
/usr/bin/python3 native/kwin-window-control/tests/render-gears.py "$lab" >"$lab/result" 2>&1 &
host=$!; procs+=("$host")
/usr/bin/python3 - "$compositor" <<'PY'
import sys
from window_chooser_driver import select_in_chooser
select_in_chooser(int(sys.argv[1]), "es2gears")
PY
# Map a fresh foreground application after dismissing the compositor picker.
GDK_BACKEND=wayland GSK_RENDERER=cairo /usr/bin/python3 tests/compositor-seat/gtk.py 'Cover' "$lab/text" "$lab/focus" >"$lab/peer.log" 2>&1 &
procs+=("$!")
for _ in $(seq 1 100); do [[ -s $lab/focus ]] && break; sleep .1; done
# Only the test operator can see the outer desktop and place its windows.
cat > "$lab/cover.js" <<'JS'
const windows = workspace.windowList();
const target = windows.find(w => w.caption === 'es2gears');
const peer = windows.find(w => w.caption === 'Cover');
const r = target.frameGeometry;
target.frameGeometry = {x:100, y:100, width:r.width, height:r.height};
peer.frameGeometry = {x:30, y:30, width:650, height:550};
workspace.activeWindow = peer;
JS
cat > "$lab/verify.js" <<'JS'
const windows = workspace.stackingOrder;
const ti = windows.findIndex(w => w.caption === 'es2gears');
const pi = windows.findIndex(w => w.caption === 'Cover');
if (ti >= 0 && pi > ti && workspace.activeWindow === windows[pi]) {
    const t = windows[ti].clientGeometry, p = windows[pi].clientGeometry;
    if (p.x <= t.x && p.y <= t.y && p.x+p.width >= t.x+t.width && p.y+p.height >= t.y+t.height) {
        console.warn('GPU-FIXTURE-COVER-VERIFIED');
    }
}
JS
run_script() {
    local id
    id=$(gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.loadScript "$lab/$1.js" "$1" | tr -cd '0-9')
    gdbus call --session --dest org.kde.KWin --object-path "/Scripting/Script$id" --method org.kde.kwin.Script.run
}
run_script cover
sleep .7
run_script verify
for _ in $(seq 1 30); do grep -q 'GPU-FIXTURE-COVER-VERIFIED' "$lab/kwin.log" && break; sleep .1; done
grep -q 'GPU-FIXTURE-COVER-VERIFIED' "$lab/kwin.log"
touch "$lab/covered"
for _ in $(seq 1 100); do
    [[ -f $lab/captured ]] && break
    kill -0 "$host" 2>/dev/null || { cat "$lab/result" >&2; exit 1; }
    sleep .1
done
[[ -f $lab/captured ]]
/usr/bin/python3 - "$compositor" <<'PYOP'
import sys
from window_chooser_driver import select_in_chooser
select_in_chooser(int(sys.argv[1]), "Stop window control")
PYOP
wait "$host" || { cat "$lab/result" >&2; exit 1; }
cat "$lab/result"
