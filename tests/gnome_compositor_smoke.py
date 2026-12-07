#!/usr/bin/env python3
"""Exercise Mutter 48 in the disposable session started by the test runner."""

import os
import socket
import math
import json
from statistics import median
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

from desktop_control.__main__ import await_state
from desktop_control.capture import CaptureStream, capture_from_pipewire
from desktop_control.input import measure_eis_keys, send_eis_key
from desktop_control.semantics import activate_button, application_for_pid, snapshot

REMOTE = "org.gnome.Mutter.RemoteDesktop"
SCREEN = "org.gnome.Mutter.ScreenCast"
REMOTE_PATH = "/org/gnome/Mutter/RemoteDesktop"
SCREEN_PATH = "/org/gnome/Mutter/ScreenCast"
DISPLAY = "org.gnome.Mutter.DisplayConfig"


def call(bus, service, path, interface, method, signature=None, *values):
    params = GLib.Variant(signature, values) if signature else None
    return bus.call_sync(
        service, path, interface, method, params, None, Gio.DBusCallFlags.NONE, 4_000, None,
    ).unpack()


def pipewire_remote():
    peer = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        peer.connect(str(Path(os.environ["PIPEWIRE_RUNTIME_DIR"]) / "pipewire-0"))
        return peer
    except BaseException:
        peer.close()
        raise


def wait_for_nodes(bus, desktop, stream, *, service=REMOTE):
    context = GLib.MainContext.default()
    observations = []
    stream_sub = bus.signal_subscribe(
        SCREEN, f"{SCREEN}.Stream", "PipeWireStreamAdded", stream,
        None, Gio.DBusSignalFlags.NONE, lambda *args: observations.append(args[-1].unpack()[0]),
    )
    try:
        call(bus, service, desktop, f"{service}.Session", "Start")
        deadline = time.monotonic() + 5
        while not observations and time.monotonic() < deadline:
            context.iteration(False)
            time.sleep(0.01)
        if not observations:
            raise RuntimeError("Mutter did not publish a PipeWire stream")
        return observations[0]
    finally:
        bus.signal_unsubscribe(stream_sub)


def assert_node_removed(node):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        result = subprocess.run(["pw-cli", "info", str(node)], capture_output=True, text=True, timeout=2)
        if "unknown global" in (result.stderr + result.stdout).lower():
            return
        time.sleep(0.05)
    raise RuntimeError(f"PipeWire node {node} remained after stopping the compositor session")


def percentiles(label, durations):
    samples = sorted(durations)
    p95 = samples[math.ceil(0.95 * len(samples)) - 1]
    print(f"MEASURED: {label}, {len(samples)} samples, median {median(samples):.1f} ms, p95 {p95:.1f} ms",
          flush=True)


def verify_key_burst(helper, fd, event_log, count=24, marker="F8"):
    event_log.write_text("")
    sent = measure_eis_keys(helper, fd, [{"F8": 66, "F9": 67}[marker]] * count)
    if len(sent) != count:
        raise RuntimeError(f"libei emitted {len(sent)} timestamps for {count} keys")
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        received = [line.split() for line in event_log.read_text().splitlines()]
        if len(received) >= len(sent):
            break
        time.sleep(0.005)
    if len(received) != len(sent):
        raise RuntimeError(f"GTK received {len(received)} of {len(sent)} sent keys")
    if any(key != marker for _, key in received):
        raise RuntimeError("A different desktop's keystroke reached this GTK fixture")
    durations = [(int(end) - start) / 1_000 for start, (end, _) in zip(sent, received, strict=True)]
    if min(durations) < 0:
        raise RuntimeError("Event timestamps do not share a monotonic clock")
    percentiles("libei dispatch to GTK key handler", durations)
    return sent


def exercise_parallel_desktop(helper, fd, events, barrier, marker):
    (barrier / f"{marker}.ready").touch()
    deadline = time.monotonic() + 20
    while not all((barrier / f"{key}.ready").exists() for key in ("F8", "F9")):
        if time.monotonic() >= deadline:
            raise RuntimeError("The other private desktop did not reach the input barrier")
        time.sleep(0.01)
    dispatched = verify_key_burst(helper, fd, events, count=64, marker=marker)
    (barrier / f"{marker}.interval").write_text(f"{dispatched[0]} {dispatched[-1]}\n")


def exercise_coexistence(helper, fd, test_dir, foreground, calculator_pid):
    events = test_dir / "input-events.log"
    events.write_text("")
    count = 64
    with subprocess.Popen(
        [sys.executable, "tests/gnome_calculator_smoke.py", "--pid", calculator_pid, "--handshake", str(test_dir)],
        stdout=subprocess.PIPE, text=True,
    ) as calculator:
        try:
            deadline = time.monotonic() + 12
            while not (test_dir / "calculator-ready").exists():
                if time.monotonic() >= deadline or calculator.poll() is not None:
                    raise RuntimeError("The Calculator in the private lab failed to become ready")
                time.sleep(0.01)
            sent = verify_key_burst(helper, fd, events, count=count)
            output, _ = calculator.communicate(timeout=12)
            if calculator.returncode:
                raise RuntimeError("Background Calculator did not finish its semantic task")
            result = json.loads(output)
            if not any(sent[0] < action < sent[-1] for action in result["actions"]):
                raise RuntimeError("No background action was acknowledged during the foreground input burst")
            if not await_state(foreground, "Fixture active"):
                raise RuntimeError("The foreground fixture lost keyboard focus")
            print(f"PASS: background Calculator reached 12 while foreground GTK received {count} keys and kept focus",
                  flush=True)
        finally:
            if calculator.poll() is None:
                calculator.terminate()


def main(test_dir, fixture_pid):
    # The private Mutter API is a test driver for this disposable compositor.
    # A normal application should use the XDG portal and its consent prompt.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if runtime != test_dir / "runtime" or os.environ.get("WAYLAND_DISPLAY") != "wayland-desktop-control":
        raise RuntimeError("Run only through tests/run_headless_semantics.sh")
    if Path(os.environ["PIPEWIRE_RUNTIME_DIR"]) != runtime:
        raise RuntimeError("The test requires its own PipeWire runtime")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    app = application_for_pid(fixture_pid, timeout=10)
    if not await_state(app, "Key event pending") or not await_state(app, "Semantic action pending"):
        raise RuntimeError("GTK fixture did not reach its initial state")

    monitors = call(bus, DISPLAY, "/org/gnome/Mutter/DisplayConfig", DISPLAY, "GetCurrentState")[1]
    if len(monitors) != 1 or monitors[0][0][0] != "Meta-0":
        raise RuntimeError(f"Expected the test compositor's sole virtual monitor, found {monitors}")
    connector = monitors[0][0][0]
    desktop, = call(bus, REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
    remote_interface = f"{REMOTE}.Session"
    try:
        session_id, = call(bus, REMOTE, desktop, "org.freedesktop.DBus.Properties", "Get",
                           "(ss)", remote_interface, "SessionId")
        screen, = call(bus, SCREEN, SCREEN_PATH, SCREEN, "CreateSession",
                       "(a{sv})", {"remote-desktop-session-id": GLib.Variant("s", session_id)})
        stream, = call(bus, SCREEN, screen, f"{SCREEN}.Session", "RecordMonitor", "(sa{sv})", connector, {})
        node = wait_for_nodes(bus, desktop, stream)

        activate_button(app, "Semantic test")
        if not await_state(app, "Semantic action observed"):
            raise RuntimeError("GTK fixture did not confirm AT-SPI activation")
        print("PASS: fixture confirmed AT-SPI activation", flush=True)

        with pipewire_remote() as peer:
            png, size = capture_from_pipewire(peer.fileno(), (node, {}))
        expected_size = (1024, 768)
        if size != expected_size or not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) < 2048:
            raise RuntimeError(f"Expected a {expected_size} PNG frame, got {size} and {len(png)} bytes")
        print(f"PASS: captured a real {size[0]}×{size[1]} PipeWire frame ({len(png)} bytes)", flush=True)
        benchmark = os.environ.get("DESKTOP_CONTROL_TEST_LATENCY") == "1"
        if benchmark:
            with pipewire_remote() as peer, CaptureStream(peer.fileno(), (node, {}), encoding="jpeg",
                                                           continuous=True) as reader:
                reader.grab()
                durations = []
                for _ in range(12):
                    start = time.monotonic()
                    frame, size = reader.grab(fresh=True)
                    if not frame.startswith(b"\xff\xd8") or size != expected_size:
                        raise RuntimeError("The warm pipeline returned an invalid JPEG")
                    durations.append((time.monotonic() - start) * 1_000)
                percentiles("warm capture request to fresh encoded frame on static desktop", durations)

        if not await_state(app, "Fixture active"):
            # Leave the empty desktop's startup overview on this private seat.
            for pressed in (True, False):
                call(bus, REMOTE, desktop, remote_interface, "NotifyKeyboardKeycode", "(ub)", 1, pressed)
        if os.environ.get("DESKTOP_CONTROL_TEST_CALCULATOR_PID") and not await_state(app, "Fixture active"):
            # Switch the private foreground seat from the Calculator to the GTK fixture.
            for code, pressed in ((56, True), (15, True), (15, False), (56, False)):
                call(bus, REMOTE, desktop, remote_interface, "NotifyKeyboardKeycode", "(ub)", code, pressed)
        if not await_state(app, "Fixture active"):
            raise RuntimeError("GTK fixture did not acquire focus in the isolated compositor")
        # F8 and F9 are harmless markers consumed by the fixtures on their private seats.
        parallel_lab = os.environ.get("DESKTOP_CONTROL_TEST_PARALLEL_LAB")
        marker = os.environ["DESKTOP_CONTROL_TEST_MARKER"] if parallel_lab else "F8"
        helper = os.environ.get("DESKTOP_CONTROL_TEST_EIS_HELPER")
        if helper:
            reply, fds = bus.call_with_unix_fd_list_sync(
                REMOTE, desktop, remote_interface, "ConnectToEIS",
                GLib.Variant("(a{sv})", ({"device-types": GLib.Variant("u", 1)},)),
                GLib.VariantType.new("(h)"), Gio.DBusCallFlags.NONE, 4_000, None, None,
            )
            fd = fds.get(reply.unpack()[0])
            try:
                calculator = os.environ.get("DESKTOP_CONTROL_TEST_CALCULATOR_PID")
                if parallel_lab:
                    exercise_parallel_desktop(Path(helper), fd, test_dir / "input-events.log",
                                              Path(parallel_lab), marker)
                elif calculator:
                    exercise_coexistence(Path(helper), fd, test_dir, app, calculator)
                elif benchmark:
                    verify_key_burst(Path(helper), fd, test_dir / "input-events.log")
                else:
                    send_eis_key(Path(helper), fd, 66)
            finally:
                os.close(fd)
        else:
            for pressed in (True, False):
                call(bus, REMOTE, desktop, remote_interface, "NotifyKeyboardKeycode", "(ub)", 66, pressed)
        if not await_state(app, f"{marker} key event observed"):
            raise RuntimeError(f"GTK fixture did not receive the compositor's {marker} event")
        print(f"PASS: fixture confirmed compositor keyboard input via {'libei' if helper else 'D-Bus'}", flush=True)

        codex_binary = os.environ.get("DESKTOP_CONTROL_TEST_CODEX")
        if codex_binary:
            from codex_app_server_smoke import image_content, run_app_server_test, text_content

            def dispatch(name):
                if name == "inspect_fixture":
                    return text_content(snapshot(app))
                if name == "activate_fixture":
                    activate_button(app, "Codex test")
                    if not await_state(app, "Codex action observed"):
                        raise RuntimeError("Fixture did not confirm the Codex action")
                    return text_content({"action_observed": True})
                with pipewire_remote() as peer:
                    image, _ = capture_from_pipewire(peer.fileno(), (node, {}))
                return image_content(image)

            run_app_server_test(Path(codex_binary), dispatch)
    finally:
        call(bus, REMOTE, desktop, remote_interface, "Stop")

    try:
        call(bus, REMOTE, desktop, remote_interface, "NotifyKeyboardKeycode", "(ub)", 66, True)
    except GLib.Error as error:
        if Gio.DBusError.get_remote_error(error) != "org.freedesktop.DBus.Error.UnknownMethod":
            raise
    else:
        raise RuntimeError("Closed compositor session accepted input")
    assert_node_removed(node)
    if not await_state(app, "Semantic action observed"):
        raise RuntimeError("AT-SPI should still be independently reachable")
    print("PASS: closing the compositor session removed capture and input while AT-SPI remained available")


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
