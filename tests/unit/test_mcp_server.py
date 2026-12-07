import io
import json

import pytest

pytest.importorskip("gi", reason="PyGObject is needed by the window backend")

from desktop_control import mcp_server  # noqa: E402


def run(*messages):
    stdin = io.StringIO("".join(json.dumps(message) + "\n" for message in messages) + "\n")
    stdout = io.StringIO()
    assert mcp_server.serve(stdin=stdin, stdout=stdout) == 0
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def call(request_id, name, arguments=None):
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}}}


def test_stdio_session_without_a_window():
    responses = run(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        call(3, "window_status"),
        call(4, "window_observe"),
        call(5, "window_press", {"button": "x"}),
        call(6, "window_release"),
    )
    assert [response["id"] for response in responses] == [1, 2, 3, 4, 5, 6]
    assert responses[0]["result"]["serverInfo"]["name"] == "linux-native-computer-use"
    names = {tool["name"] for tool in responses[1]["result"]["tools"]}
    assert names == {"window_select", "window_status", "window_observe", "window_press", "window_set_text",
                     "window_release"}
    assert json.loads(responses[2]["result"]["content"][0]["text"]) == {"selected": False}
    assert responses[3]["result"]["isError"] and "window_select" in responses[3]["result"]["content"][0]["text"]
    assert responses[4]["result"]["isError"]
    assert json.loads(responses[5]["result"]["content"][0]["text"]) == {"released": False}


def test_parse_errors_are_reported():
    stdout = io.StringIO()
    mcp_server.serve(stdin=io.StringIO("{bad\n"), stdout=stdout)
    assert json.loads(stdout.getvalue())["error"]["code"] == -32700


class FakeGate:
    def __init__(self):
        self.open = True

    def require_open(self):
        if not self.open:
            raise PermissionError("revoked")


class FakeTools:
    def __init__(self):
        self.calls = []

    def dispatch(self, name, arguments):
        self.calls.append((name, arguments))
        return [{"type": "inputText", "text": '{"accepted": true}'}]


def selected_backend():
    backend = mcp_server.WindowBackend()
    backend.resources = __import__("contextlib").ExitStack()
    backend.gate, backend.tools_api = FakeGate(), FakeTools()
    backend.description = {"selected": True, "title": "Calculator"}
    return backend


def test_dispatch_through_selected_window():
    backend = selected_backend()
    content = backend.call("window_press", {"button": "abc"})
    assert content == [{"type": "text", "text": '{"accepted": true}'}]
    assert backend.tools_api.calls == [("window_press", {"button": "abc"})]


def test_revocation_releases_the_window():
    backend = selected_backend()
    backend.gate.open = False
    with pytest.raises(mcp_server.ToolFailure, match="No window is selected"):
        backend.call("window_observe", {})
    assert backend.resources is None and backend.description == {}


def test_glib_error_during_idle_poll_releases_instead_of_crashing():
    from gi.repository import GLib

    backend = selected_backend()

    def vanished():
        raise GLib.Error("The application vanished")

    backend.gate.require_open = vanished
    backend.poll()
    assert backend.resources is None


def test_unreadable_input_ends_the_server():
    class Broken:
        def __iter__(self):
            raise ValueError("undecodable")

    assert mcp_server.serve(stdin=Broken(), stdout=io.StringIO()) == 0
