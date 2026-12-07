"""Verify denied consent, stale frame refusal, and revocation by the target Qt app."""

import os
import subprocess
import threading
from contextlib import ExitStack

from codex_app_server_smoke import call_item, scripted_home
from desktop_control.semantics import applications_for_pid, elements, top_level_windows
from portal_capture_scope_smoke import activate_named
from qt_bridge_access_check import verify_unbound
from qt_surface_turn import approve_qt_window, capture


def verify(directory, qt, host_args, document):
    verify_unbound(qt.pid)
    original = document.read_text()
    calls = []
    def refused(_):
        calls.append(True)
        raise RuntimeError("The model was contacted before the app approved the request")
    with scripted_home(refused) as home, subprocess.Popen(
        [*host_args, "--visual", "--prompt", "Inspect the window."],
        env={**os.environ, "CODEX_HOME": str(home)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as host:
        try:
            approve_qt_window(qt.pid, host, allow=False)
            _, err = host.communicate(timeout=8)
            if calls or not host.returncode or "declined" not in err.lower():
                raise RuntimeError(f"Denial did not cancel the grant before model invocation: {err}")
        finally:
            if host.poll() is None:
                host.terminate()

    paused, release = threading.Event(), threading.Event()
    tokens = []
    failures = []
    def step(body):
        try:
            i = sum(o.get("type") == "function_call_output" for o in body["input"])
            if i == 0:
                return call_item(i, "window_capture", {})
            if i in (1, 2, 4):
                token, w, h = capture(body, i - 1, directory / "revocation-frame.png")
                tokens.append(token)
                if i == 1:
                    return call_item(i, "window_capture", {})
                if i == 4:
                    paused.set()
                    if not release.wait(14):
                        raise RuntimeError("Timed out waiting for the application's Stop")
                return call_item(i, "window_click", {"frame": tokens[0] if i == 2 else token, "x": w // 2, "y": h // 2})
            if i == 3:
                output = next(v["output"] for v in body["input"] if v.get("call_id") == "call_desktop_2"
                              and v.get("type") == "function_call_output")
                if "latest unused window frame" not in str(output):
                    raise RuntimeError(f"The stale frame was accepted or refused for a different reason: {output!r}")
                return call_item(i, "window_capture", {})
            raise RuntimeError("A revoked frame was dispatched to the app")
        except Exception as error:
            failures.append(error)
            raise

    with ExitStack() as stack:
        home = stack.enter_context(scripted_home(step))
        host = stack.enter_context(subprocess.Popen(
            [*host_args, "--visual", "--prompt", "Inspect the window and click its editor."],
            env={**os.environ, "CODEX_HOME": str(home)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        stack.callback(host.terminate)
        stack.callback(release.set)
        approve_qt_window(qt.pid, host)
        if not paused.wait(20):
            raise RuntimeError(f"Could not obtain a fresh model frame: {failures}")
        matches = [node for app in applications_for_pid(qt.pid) for root in top_level_windows(app)
                   for node, _ in elements(root, limit=2500) if node.get_name() == "Stop window control"]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one application-owned Stop action; found {len(matches)}")
        activate_named(matches, "Stop window control")
        # Wait for host invalidation before returning the retained frame to the model.
        # The model server is a separate thread; killing the engine does not unblock it.
        if host.wait(timeout=8) == 0:
            raise RuntimeError("Target revocation failed to terminate the active host")
        release.set()
        err = host.stderr.read()
        if "visual grant" not in err and "bridge connection" not in err:
            raise RuntimeError(f"Unexpected reason for window turn termination: {err}")
    if failures or document.read_text() != original:
        raise RuntimeError(f"The closed/declined grant affected the editor: {failures}")
    print("PASS: denied Qt permission prevented model startup, an old frame could not click, "
          "and FeatherPad's own Stop ended the host while the model held a fresh frame", flush=True)
