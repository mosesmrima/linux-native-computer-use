#!/bin/bash
set -eu
cd "$(dirname "$0")/../../.."
if [[ ${1:-} != --session ]]; then
    lab=$(mktemp -d)
    mkdir -m 700 "$lab"/{runtime,config,state,cache,data}
    export XDG_RUNTIME_DIR="$lab/runtime" XDG_CONFIG_HOME="$lab/config" XDG_STATE_HOME="$lab/state" XDG_CACHE_HOME="$lab/cache" XDG_DATA_HOME="$lab/data"
    export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=wayland WAYLAND_DISPLAY=wayland-kde-lab GDK_BACKEND=wayland GSK_RENDERER=cairo
    export QT_PLUGIN_PATH="${KWIN_TRIAL_PLUGIN_DIR:?provide the patched plugin directory}${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}"
    : "${KWIN_TRIAL_LIBRARY_DIR:?provide the matching KWin library directory}"
    unset DISPLAY SESSION_MANAGER AT_SPI_BUS_ADDRESS NATIVE_WINDOW_CONTROL_TRIAL
    echo "KWin scoped operation artifacts in $lab"
    exec timeout --kill-after=3s 110s dbus-run-session -- bash "${BASH_SOURCE[0]}" --session "$lab"
fi
[[ $2 == /tmp/* && $XDG_RUNTIME_DIR == "$2/runtime" && $WAYLAND_DISPLAY == wayland-kde-lab ]]
lab=$2
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 GTK_A11Y=atspi GSETTINGS_BACKEND=keyfile
gsettings set org.gnome.desktop.interface toolkit-accessibility true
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
if [[ -n ${KWIN_TRIAL_LIBRARY_DIR:-} ]]; then
    [[ $KWIN_TRIAL_LIBRARY_DIR == /* && -f $KWIN_TRIAL_LIBRARY_DIR/libkwin.so.6 ]] || {
        echo "KWIN_TRIAL_LIBRARY_DIR must contain the patched libkwin.so.6" >&2
        exit 1
    }
    kwin_env=("LD_LIBRARY_PATH=$KWIN_TRIAL_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
fi
printf '[Plugins]\nwindowcontroltrialEnabled=true\n' >"$XDG_CONFIG_HOME/kwinrc"
env -u NATIVE_WINDOW_CONTROL_TRIAL "${kwin_env[@]}" NATIVE_WINDOW_CONTROL=1 "${KWIN_BIN:-kwin_wayland}" --x11-display "$DISPLAY" --no-lockscreen --no-global-shortcuts --no-kactivities --width 1100 --height 700 --socket "$WAYLAND_DISPLAY" >"$lab/kwin.log" 2>&1 &
procs+=("$!")
for _ in $(seq 1 90); do test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" && break; sleep .1; done
gdbus wait --session --timeout 15 org.kde.KWin
gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.freedesktop.DBus.Properties.Get org.kde.KWin.Plugins LoadedPlugins | grep -q windowcontroltrial
tr '\0' '\n' <"/proc/${procs[1]}/environ" | grep -Fxq NATIVE_WINDOW_CONTROL=1
if tr '\0' '\n' <"/proc/${procs[1]}/environ" | grep -q '^NATIVE_WINDOW_CONTROL_TRIAL='; then exit 1; fi
export GTK_A11Y=atspi
export PYTHONPATH="$PWD:$PWD/tests"
for tag in A B; do
    gtk_env=()
    if [[ -n ${GTK_V7_LIBRARY_DIR:-} ]]; then
        [[ $GTK_V7_LIBRARY_DIR == /* && -e $GTK_V7_LIBRARY_DIR/libgtk-4.so.1 ]]
        gtk_env=("LD_LIBRARY_PATH=$GTK_V7_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
    fi
    env "${gtk_env[@]}" WAYLAND_DEBUG=client /usr/bin/python3 native/kwin-window-control/tests/scoped-gtk.py "$lab" "$tag" >"$lab/$tag.out" 2>"$lab/$tag.trace" &
    procs+=("$!")
    for _ in $(seq 1 120); do [[ -f $lab/ready-$tag ]] && break; sleep .1; done
done
/usr/bin/python3 tests/compositor-seat/gtk.py 'My Notes' "$lab/peer-text" "$lab/peer-focus" >"$lab/peer.log" 2>&1 &
procs+=("$!")
for _ in $(seq 1 120); do [[ -s $lab/peer-focus ]] && break; sleep .1; done
cat >"$lab/layout.js" <<'JS'
for (const w of workspace.windowList()) {
  const positions = {'Approved A': 10,'Approved B':360,'Sibling A':715,'My Notes':715};
  if (w.captionNormal in positions) w.frameGeometry = {x:positions[w.captionNormal], y:75, width:340, height:490};
  if (w.captionNormal === 'My Notes') workspace.activeWindow=w;
}
JS
id=$(gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.loadScript "$lab/layout.js" layout | tr -cd '0-9')
gdbus call --session --dest org.kde.KWin --object-path "/Scripting/Script$id" --method org.kde.kwin.Script.run
sleep .6
if [[ ${KWIN_SCOPED_RECORDING:-0} == 1 ]]; then
    ffmpeg -nostdin -loglevel error -f x11grab -video_size 1100x700 -framerate 12 -i "$DISPLAY" \
        -an -c:v libx264 -threads 2 -preset veryfast -crf 21 -pix_fmt yuv420p -movflags +faststart \
        "$lab/kwin-scoped.mp4" >"$lab/record.log" 2>&1 &
    recorder=$!
    procs+=("$recorder")
fi
/usr/bin/python3 native/kwin-window-control/tests/scoped-operations.py "$lab" "${procs[1]}"
if [[ -n ${recorder:-} ]]; then
    kill -INT "$recorder"
    wait "$recorder" || [[ $? == 255 ]]
    ffprobe -v error -select_streams v:0 -show_entries stream=width,height,duration,nb_frames "$lab/kwin-scoped.mp4"
fi
# Existing client bindings and GTK-shell resources must survive controller unload.
gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.UnloadPlugin windowcontroltrial
if gdbus call --session --dest org.kde.KWin --object-path /WindowControlTrial --method org.example.KWin.WindowControlTrial.State >/dev/null 2>&1; then
    echo "Unloaded controller still exported its grant interface" >&2
    exit 1
fi
for app in A B; do
    gdbus call --session --dest "org.example.NativeWindow$app" --object-path "/org/example/NativeWindow$app" --method org.freedesktop.DBus.Peer.Ping
done
gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.LoadPlugin windowcontroltrial | grep -q true
/usr/bin/python3 - "$lab" "${procs[1]}" <<'PY'
import sys
from desktop_control.compositor_trial import WindowGrant
from window_chooser_driver import select_in_chooser
import subprocess
import time
grant = WindowGrant()
try:
    assert grant.call('State') == ('closed',)
    assert grant.call('Request') == (True,)
    select_in_chooser(int(sys.argv[2]), 'Approved B')
    for _ in range(80):
        if grant.call('State') == ('approved',): break
        time.sleep(.05)
    assert grant.call('State') == ('approved',), 'No new grant after plugin reload'
    subprocess.run(['xdotool','mousemove','930','200','click','1'],check=True)
    for _ in range(80):
        name, path = grant.call('SemanticTarget')
        if name and path: break
        time.sleep(.05)
    assert name.startswith(':') and '/NativeWindowB/window/' in path, (name, path, grant.call('State'), grant.call('WindowSize'))
    assert 'mark' in grant.call('WindowActions')[0]
    print('PASS: the provider unloaded, reloaded and reapproved an existing GTK client')
finally:
    grant.stop()
    grant.bus.close_sync(None)
PY
