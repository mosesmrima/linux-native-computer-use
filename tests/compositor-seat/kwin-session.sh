#!/bin/bash
set -eu
lab=$1
export NATIVE_WINDOW_CONTROL_TRIAL=1
xd=$(command -v xdotool)
read -r number < <(python3 -c 'import secrets;print(500+secrets.randbelow(6000))')
export DISPLAY=:$number XAUTHORITY="$lab/xauth"
touch "$XAUTHORITY"; chmod 600 "$XAUTHORITY"
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
"${XVFB:-Xvfb}" "$DISPLAY" -auth "$XAUTHORITY" -screen 0 1100x700x24 -nolisten tcp >"$lab/x.log" 2>&1 &
procs=("$!")
trap 'kill "${procs[@]}" 2>/dev/null || :; wait 2>/dev/null || :' EXIT
for _ in $(seq 1 80); do xdpyinfo >/dev/null 2>&1 && break; sleep .1; done
kwin_env=()
if [[ ${KWIN_CONTROL_TEST_MODE:-trial} == opt-in ]]; then
    [[ $XDG_CONFIG_HOME == "$lab/config" ]]
    printf '%s\n' '[Plugins]' 'windowcontroltrialEnabled=true' > "$XDG_CONFIG_HOME/kwinrc"
    kwin_env=(-u NATIVE_WINDOW_CONTROL_TRIAL NATIVE_WINDOW_CONTROL=1)
fi
if [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} || ${COMPOSITOR_ELECTRON_SIBLING:-0} == 1 ]]; then
    export NO_AT_BRIDGE=0 QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 GSETTINGS_BACKEND=keyfile
    gsettings set org.gnome.desktop.interface toolkit-accessibility true
fi
if [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} ]]; then
    [[ $KWIN_TRIAL_LIBRARY_DIR == /* && -f $KWIN_TRIAL_LIBRARY_DIR/libkwin.so.6 ]] || {
        echo "KWIN_TRIAL_LIBRARY_DIR must contain the patched libkwin.so.6" >&2
        exit 1
    }
    kwin_env+=("LD_LIBRARY_PATH=$KWIN_TRIAL_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
fi
env "${kwin_env[@]}" "${KWIN_BIN:-kwin_wayland}" --x11-display "$DISPLAY" --no-lockscreen --no-global-shortcuts --no-kactivities --width 1100 --height 700 --socket "$WAYLAND_DISPLAY" >"$lab/kwin.log" 2>&1 &
compositor=$!
procs+=("$compositor")
for _ in $(seq 1 90); do test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" && break; sleep .1; done
gdbus wait --session --timeout 15 org.kde.KWin
if [[ ${KWIN_CONTROL_TEST_MODE:-trial} == opt-in ]]; then
    gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.freedesktop.DBus.Properties.Get org.kde.KWin.Plugins LoadedPlugins | grep -q windowcontroltrial
else
    gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.LoadPlugin windowcontroltrial
fi
if [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} ]]; then
    core=$(realpath "$KWIN_TRIAL_LIBRARY_DIR/libkwin.so.6")
    grep -Fq -- "$core" "/proc/$compositor/maps" || { echo "KWin loaded a different core library" >&2; exit 1; }
    sha256sum "$core" >"$lab/compositor-builds"
    if [[ -n ${KWIN_TRIAL_PLUGIN_DIR:-} ]]; then
        plugin=$(realpath "$KWIN_TRIAL_PLUGIN_DIR/kwin/plugins/windowcontroltrial.so")
        grep -Fq -- "$plugin" "/proc/$compositor/maps" || { echo "KWin loaded a different window control plugin" >&2; exit 1; }
        sha256sum "$plugin" >>"$lab/compositor-builds"
    fi
fi
export QT_QPA_PLATFORM=wayland
if [[ -n ${COMPOSITOR_COMPARISON:-} ]]; then
    export GTK_A11Y=atspi
    title=Venue
    target=(/usr/bin/python3 tests/compositor-seat/compare_backends.py app "$lab")
elif [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    title=Venue
    target=(/usr/bin/python3 tests/compositor-seat/vscode_editor.py "$lab")
elif [[ -n ${COMPOSITOR_ELECTRON:-} ]]; then
    target=("$COMPOSITOR_ELECTRON" --user-data-dir="$lab/profile" --ozone-platform=wayland --disable-gpu "$PWD/tests/compositor-seat/electron")
    title="Electron window"
    electron_mode=${COMPOSITOR_ELECTRON_MODE:-positive}
    case "$electron_mode" in positive|refusal|takeover) ;; *) echo "Unknown Electron test mode" >&2; exit 1;; esac
    export ELECTRON_TEST_EVENTS="$lab/electron-events"
else
    target=(/usr/bin/python3 tests/compositor-seat/gtk.py 'Venue' "$lab/target-text")
    title=Venue
fi
WAYLAND_DEBUG=client "${target[@]}" >"$lab/target.out" 2>"$lab/wayland.log" &
procs+=("$!")
if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    for _ in $(seq 1 900); do
        test -f "$lab/vscode-ready" && break
        kill -0 "${procs[-1]}" || exit 1
        sleep .1
    done
    test -f "$lab/vscode-ready"
else
    for _ in $(seq 1 200); do
        if grep -Fq "set_title(\"$title\")" "$lab/wayland.log" && grep -q 'ack_configure' "$lab/wayland.log"; then break; fi
        sleep .1
    done
    grep -Fq "set_title(\"$title\")" "$lab/wayland.log"
    grep -q 'ack_configure' "$lab/wayland.log"
    if [[ -n ${COMPOSITOR_ELECTRON:-} ]]; then
        /usr/bin/python3 tests/compositor-seat/electron_checks.py ready "$lab"
    fi
fi
/usr/bin/python3 tests/compositor-seat/gtk.py 'My Notes' "$lab/peer-text" "$lab/peer-focus" >"$lab/peer.out" 2>&1 &
peer=$!
procs+=("$peer")
for _ in $(seq 1 200); do
    [[ -s $lab/peer-focus ]] && break
    kill -0 "$peer" || exit 1
    sleep .1
done
[[ -s $lab/peer-focus ]]
sleep .4
w=$("$xd" search --name 'KWin' | tail -1)
if [ -n "$w" ]; then "$xd" windowfocus "$w"; fi
if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    echo 'const hasCode = true, comparisonFixture = false;' > "$lab/layout.js"
else
    if [[ -n ${COMPOSITOR_COMPARISON:-} ]]; then
        echo 'const hasCode = false, comparisonFixture = true;' > "$lab/layout.js"
    else
        echo 'const hasCode = false, comparisonFixture = false;' > "$lab/layout.js"
    fi
fi
cat >>"$lab/layout.js" <<'JS'
const hasElectron = workspace.windowList().some(w => w.caption === "Electron window");
for (const w of workspace.windowList()) {
  if (["Venue", "Electron window"].includes(w.caption)) w.frameGeometry = {x:20, y:50, width:hasCode ? 830 : 505,height:550};
  if (w.caption === "Private memo") w.frameGeometry = {x:265,y:95,width:505,height:550};
  if (w.caption === "My Notes") w.frameGeometry = {x:hasCode ? 608 : (hasElectron || comparisonFixture) ? 453 : 565,y:50,width:hasCode ? 470 : 505,height:550};
}
const sibling = workspace.windowList().find(w => w.caption === "Private memo");
if (sibling) {
  workspace.activeWindow = sibling;
  workspace.activeWindow = workspace.windowList().find(w => w.caption === "My Notes");
}
JS
index=$(gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.loadScript "$lab/layout.js" layout | tr -cd '0-9')
gdbus call --session --dest org.kde.KWin --object-path "/Scripting/Script$index" --method org.kde.kwin.Script.run
ffmpeg -nostdin -loglevel error -f x11grab -video_size 1100x700 -framerate 15 -i "$DISPLAY" -c:v libx264 -preset ultrafast -pix_fmt yuv420p "$lab/desktop.mp4" >"$lab/ffmpeg.log" 2>&1 &
rec=$!; procs+=("$rec")
prompt="Click in the document and type exactly 'venue confirmed for friday'. Verify the result with a new window capture."
if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    prompt=$(/usr/bin/python3 tests/compositor-seat/vscode_editor.py --prompt)
elif [[ -n ${COMPOSITOR_ELECTRON:-} ]]; then
    prompt="Use the approved Electron window. Click in the Venue confirmation field and type exactly 'venue confirmed for friday'. Verify the result with a new window capture. Preserve the unsaved draft."
fi
if [[ -n ${COMPOSITOR_COMPARISON:-} ]]; then
    driver=(/usr/bin/python3 tests/compositor-seat/compare_backends.py measure "$lab")
elif [[ ${electron_mode:-} == takeover ]]; then
    driver=(/usr/bin/python3 tests/compositor-seat/takeover_checks.py "$lab")
elif [[ ${electron_mode:-} == refusal ]]; then
    driver=(/usr/bin/python3 tests/compositor-seat/electron_refusal.py "$lab")
elif [ "${COMPOSITOR_SIGNED_IN:-0}" = 1 ]; then
    if [[ -n ${COMPOSITOR_CODEX_WINDOW:-} ]]; then
        [[ $COMPOSITOR_CODEX_WINDOW == /* && -x $COMPOSITOR_CODEX_WINDOW ]] || exit 2
        driver=("$COMPOSITOR_CODEX_WINDOW" --compositor --trace-actions --prompt "$prompt")
    else
        driver=(/usr/bin/python3 -m desktop_control.compositor_trial --trace-actions --prompt "$prompt")
    fi
else
    driver=(/usr/bin/python3 tests/compositor-seat/codex_turn.py "$lab")
fi
if [[ ${COMPOSITOR_SKY_WINDOW:-0} == 1 ]]; then
    driver=("${SKY_NODE:-/usr/lib/chatgpt/resources/cua_node/bin/node}" tests/sky_window_smoke.mjs "$lab")
fi
PYTHONPATH="$PWD:$PWD/tests" "${driver[@]}" >"$lab/host.log" 2>&1 &
host=$!; procs+=("$host")
echo "$DISPLAY" > "$lab/display"
touch "$lab/ready"
# These coordinates belong to the fixed-size Xvfb created above. This driver
# represents the operator in the test and lives outside the Codex turn.
if [[ ${COMPOSITOR_COMPARISON:-} == vercel ]]; then
    : # Upstream semantic refs do not open a compositor input picker.
elif [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} || ${COMPOSITOR_ELECTRON_SIBLING:-0} == 1 ]]; then
    PYTHONPATH="$PWD:$PWD/tests" /usr/bin/python3 - "$compositor" "$title" <<'PYOPER'
import sys
from window_chooser_driver import select_in_chooser
select_in_chooser(int(sys.argv[1]), sys.argv[2])
PYOPER
else
    /usr/bin/python3 tests/compositor-seat/choose_kwin_button.py "$title"
fi
"$xd" mousemove 780 190 click 1
if [[ ${electron_mode:-} == takeover ]]; then
    PYTHONPATH="$PWD:$PWD/tests" /usr/bin/python3 tests/compositor-seat/kwin_takeover.py "$lab"
    wait "$host"
else
    focus_lines=$(wc -l <"$lab/peer-focus")
    test "$(tail -n 1 "$lab/peer-focus")" = 1
    date +%s%3N >"$lab/peer-start"
    touch "$lab/go"
    until ! kill -0 "$host" 2>/dev/null; do
        "$xd" type --delay 125 'my notes stay here. '
        echo 'my notes stay here. ' | tr -d '\n' >>"$lab/sent"
    done
    date +%s%3N >"$lab/peer-finish"
    wait "$host"
    if tail -n "+$((focus_lines + 1))" "$lab/peer-focus" | grep -qx 0; then
        echo 'Foreground editor lost focus' >&2
        exit 1
    fi
    cmp "$lab/sent" "$lab/peer-text"
    if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
        /usr/bin/python3 tests/compositor-seat/vscode_editor.py --verify "$lab"
    elif [[ -n ${COMPOSITOR_ELECTRON:-} ]]; then
        /usr/bin/python3 tests/compositor-seat/electron_checks.py "$electron_mode" "$lab"
    else
        test "$(cat "$lab/target-text")" = 'venue confirmed for friday'
    fi
fi
if [[ ${electron_mode:-} == positive || ${electron_mode:-} == takeover || ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then
    protocol="$lab/wayland.log"
    if [[ ${COMPOSITOR_TRIAL_CASE:-} == vscode ]]; then protocol="$lab/vscode.log"; fi
    grep -Eq 'wl_seat[#@][0-9]+\.name\("seat0"\)' "$protocol"
    if grep -Eq 'wl_seat[#@][0-9]+\.name\("window-control-trial"\)' "$protocol"; then
        echo "Unexpected second seat advertised to the already-open app" >&2
        exit 1
    fi
fi
sleep 2
kill -INT "$rec"; wait "$rec" || true
ffmpeg -nostdin -v error -i "$lab/desktop.mp4" -f null -
if [[ ${COMPOSITOR_ELECTRON_SIBLING:-0} == 1 && ${electron_mode:-} == positive && ${COMPOSITOR_SIGNED_IN:-0} != 1 ]]; then
    cat > "$lab/observe-geometry.js" <<'JSGEO'
const target = workspace.windowList().find(w => w.caption === "Electron window");
const r = target.clientGeometry;
console.warn("WINDOW-TEST-CLIENT=" + [r.x, r.y].join(","));
JSGEO
    index=$(gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.loadScript "$lab/observe-geometry.js" geometry | tr -cd '0-9')
    gdbus call --session --dest org.kde.KWin --object-path "/Scripting/Script$index" --method org.kde.kwin.Script.run
    for _ in $(seq 1 30); do grep -q 'WINDOW-TEST-CLIENT=' "$lab/kwin.log" && break; sleep .1; done
    origin=$(sed -n 's/^.*WINDOW-TEST-CLIENT=\([0-9]*,[0-9]*\).*$/\1/p' "$lab/kwin.log" | tail -1)
    [[ $origin =~ ^[0-9]+,[0-9]+$ ]]
    /usr/bin/python3 tests/compositor-seat/electron_checks.py covered "$lab" desktop.mp4 "${origin%,*}" "${origin#*,}"
fi
echo "PASS: selected window, independent foreground typing and monitor recording verified in $lab"
