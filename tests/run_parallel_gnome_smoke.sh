#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
: "${DESKTOP_CONTROL_TEST_EIS_HELPER:?Set to the built libei helper}"
barrier=$(mktemp -d)
trap 'rm -rf -- "$barrier"' EXIT
unset DESKTOP_CONTROL_TEST_COEXISTENCE DESKTOP_CONTROL_TEST_PORTAL_PROMPT
unset DESKTOP_CONTROL_TEST_PORTAL_RESTORE DESKTOP_CONTROL_TEST_CODEX
unset DESKTOP_CONTROL_TEST_WINDOW_CAPTURE DESKTOP_CONTROL_TEST_SEMANTIC_WINDOW DESKTOP_CONTROL_TEST_WINDOW_BINDING
export DESKTOP_CONTROL_TEST_PARALLEL_LAB="$barrier"

DESKTOP_CONTROL_TEST_MARKER=F8 tests/run_headless_semantics.sh >"$barrier/F8.log" 2>&1 &
first=$!
DESKTOP_CONTROL_TEST_MARKER=F9 tests/run_headless_semantics.sh >"$barrier/F9.log" 2>&1 &
second=$!
status=0
wait "$first" || status=1
wait "$second" || status=1
cat "$barrier/F8.log" "$barrier/F9.log"
test "$status" -eq 0
read -r f8_begin f8_end <"$barrier/F8.interval"
read -r f9_begin f9_end <"$barrier/F9.interval"
if [ "$f8_begin" -ge "$f9_end" ] || [ "$f9_begin" -ge "$f8_end" ]; then
    echo "The independent keyboard dispatch intervals did not overlap" >&2
    exit 1
fi
echo "PASS: both private Wayland desktops received only their own keys during overlapping dispatch"

if test "${DESKTOP_CONTROL_TEST_POINTER:-0}" = 1; then
    read -r left_start left_end <"$barrier/F8.chord-interval"
    read -r right_start right_end <"$barrier/F9.chord-interval"
    if [ "$right_start" -gt "$left_start" ]; then left_start=$right_start; fi
    if [ "$right_end" -lt "$left_end" ]; then left_end=$right_end; fi
    overlap=$((left_end - left_start))
    test "$overlap" -gt 0 || { echo "No application-side chord overlap" >&2; exit 1; }
    echo "PASS: independent Sky clients held different three-key chords simultaneously for ${overlap} ms"
fi
