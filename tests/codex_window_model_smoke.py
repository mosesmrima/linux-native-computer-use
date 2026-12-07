"""Opt-in test with the configured model and a disposable window of synthetic controls."""

import json
import os
import subprocess
import sys
from pathlib import Path

from desktop_control.semantics import AccessibleRef, SemanticWindow, application_for_pid
from portal_capture_scope_smoke import private_lab
from semantic_window_smoke import find_window, labels


def run(directory, compositor_pid):
    private_lab(directory, compositor_pid)
    fixture = subprocess.Popen([sys.executable, "tests/gtk_semantic_fixture.py"],
                               env={**os.environ, "DESKTOP_CONTROL_EDITABLE_FIXTURE": "1"},
                               stdout=subprocess.PIPE, text=True)
    try:
        if fixture.stdout.readline().strip() != "semantic-fixture-ready":
            raise RuntimeError("The synthetic fixture failed to start")
        app = application_for_pid(fixture.pid)
        ref = AccessibleRef.from_node(find_window(app, "left"))
        scope = SemanticWindow(app, ref)
        sibling = SemanticWindow(app, AccessibleRef.from_node(find_window(app, "right")))
        marker = "Music café 42"
        prompt = (f"Inspect the selected window, replace its editable field with exactly {marker}, "
                  "and activate Apply. Verify the result and tell me the status label.")
        command = [sys.executable, "-m", "desktop_control", "codex-window", str(fixture.pid),
                   "--window", ref.provider, ref.path, "--prompt", prompt, "--timeout", "110"]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=125)
        if completed.returncode:
            raise RuntimeError(completed.stderr.strip())
        response = json.loads(completed.stdout)["response"]
        result = scope.observe()
        if ("left applied" not in labels(result) or "left applied" not in response.lower()
                or not any(item.get("text") == marker for item in result)
                or "right pending" not in labels(sibling.observe())):
            raise RuntimeError(f"The configured model did not verify the requested change: {response!r}, {result}")
        print("PASS: the configured model edited the synthetic Unicode field, activated Apply and reported "
              "the actual status through the installed Codex engine", flush=True)
    finally:
        fixture.terminate()
        fixture.wait(timeout=4)


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
