"""Script the bundled Codex engine through the compositor's granted window."""
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from electron_checks import edit_chunks
from check_foreign import check as check_secondary_grant
from codex_app_server_smoke import call_item, message_item, scripted_home, tool_output
from desktop_control.compositor_trial import WindowGrant, run
from qt_surface_turn import capture


def verify(directory):
    index = 0
    last_frame = None
    failure = None
    electron = bool(os.environ.get("COMPOSITOR_ELECTRON"))
    confirmed_stop = False

    registered = set()

    class ObservedGrant(WindowGrant):
        def tools(self):
            definitions = super().tools()
            registered.update(tool["name"] for tool in definitions)
            return definitions

        # Exercise the caller's real bus identity after its synchronous Stop
        # acknowledgement, just before the host closes the private connection.
        def call(self, method, signature=None, args=()):
            nonlocal confirmed_stop
            result = super().call(method, signature, args)
            if method == "Stop" and last_frame is not None:
                if (super().call("State") != ("closed",) or super().call("Capture") != ({},) or
                        super().call("Click", "(sii)", (last_frame, 2, 2)) != (False,) or
                        super().call("Type", "(s)", ("late edit",)) != (False,)):
                    raise RuntimeError("The owner retained authority after Stop returned")
                confirmed_stop = True
            return result

    actions = ["initial capture", "initial click"]
    if electron:
        actions += ["capture again", "second click"]
    if electron and os.environ.get("COMPOSITOR_ELECTRON_UNICODE") == "1":
        actions.append("unsupported text")
    chunks = edit_chunks()
    actions += [*chunks, "final capture", "finish"]
    click_steps = {"initial click", "second click"}
    type_steps = set(chunks)

    def step(body, i):
        nonlocal last_frame
        if i and actions[i - 1] == "unsupported text":
            item = next(item for item in body["input"] if item.get("type") == "function_call_output"
                        and item.get("call_id") == f"call_desktop_{i-1}")
            if "withheld" not in str(item["output"]):
                raise RuntimeError("Supplementary input was not refused before dispatch")
        if i and actions[i - 1] in click_steps | type_steps:
            try:
                dispatched = tool_output(body, i - 1).get("dispatched")
            except ValueError:
                item = next(item for item in body["input"] if item.get("type") == "function_call_output"
                            and item.get("call_id") == f"call_desktop_{i-1}")
                message = str(item["output"])
                if actions[i - 1] == "second click" and "frame changed" in message and actions.count("second click") < 5:
                    # A caret repaint can legitimately invalidate this screenshot.
                    # Request another frame through Codex, then retry the same point.
                    actions[i:i] = ["capture again", "second click"]
                    return call_item(i, "window_capture", {})
                raise RuntimeError(f"Action {i - 1}: {message[:250]}") from None
            if dispatched is not True:
                raise RuntimeError(f"Action {i - 1} failed")
        action = actions[i]
        if action == "initial capture":
            names = {t.get("name", t.get("type")) for t in body["tools"]}
            allowed = {"window_capture", "window_click", "window_type", "window_scroll", "window_tree",
                       "window_click_button", "window_actions", "window_action", "window_key", "window_drag"}
            if (names - {"request_user_input"} != registered or not registered <= allowed
                    or not {"window_capture", "window_click", "window_type"} <= registered):
                raise RuntimeError("Unexpected capabilities in the scoped model turn")
            deadline = time.monotonic() + 15
            while not (directory / "go").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Missing foreground typing")
                time.sleep(.05)
        if action in {"initial capture", "capture again", "final capture"}:
            return call_item(i, "window_capture", {})
        if action in click_steps:
            from electron_checks import check_frame, click_point
            file = directory / ("agent.png" if action == "initial click" else "agent-second.png")
            frame, width, height = capture(body, i - 1, file)
            if electron:
                check_frame(file)
            x, y = click_point(width, height)
            if action == "initial click":
                check_secondary_grant(frame)
                subprocess.run([sys.executable, str(Path(__file__).with_name("check_foreign.py"))], check=True)
                if electron:
                    # Both clicks target the confirmation field. The second
                    # must move the app's pointer on the same selected surface.
                    first_x = width // 4
                    (directory / "click-delta").write_text(str(x - first_x))
                    x = first_x
            return call_item(i, "window_click", {"frame": frame, "x": x, "y": y})
        if action == "unsupported text":
            return call_item(i, "window_type", {"text": "untouched🌍"})
        if action in type_steps:
            time.sleep(.7)
            return call_item(i, "window_type", {"text": action})
        file = directory / "agent-after.png"
        last_frame, _, _ = capture(body, i - 1, file)
        if electron:
            from electron_checks import check_frame
            check_frame(file)
        return message_item("The window edit is complete.")

    def choose(body):
        nonlocal index, failure
        i = index
        index += 1
        try:
            return step(body, i)
        except (ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as error:
            failure = error
            return message_item(f"Window action failed at step {i}.")

    with scripted_home(choose) as temp, patch("desktop_control.compositor_trial.WindowGrant", ObservedGrant):
        os.environ["CODEX_HOME"] = str(temp)
        result = run("Click the approved document and enter the venue confirmation.",
                     "/usr/lib/chatgpt/resources/codex")
    if failure:
        raise RuntimeError(f"Scoped input acceptance failed: {failure}") from failure
    if index != len(actions) or result["response"] != "The window edit is complete.":
        raise RuntimeError("Expected every step of the scoped turn")
    if not confirmed_stop:
        raise RuntimeError("The closing owner did not complete the after-Stop checks")
    print("PASS: model received both frames and dispatched the edit; the same owner lost capture and input after Stop", flush=True)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
