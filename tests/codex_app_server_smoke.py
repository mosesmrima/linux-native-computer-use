"""Test the installed Codex harness against local, scripted model responses."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_control.codex import AppServer, function

TOOLS = {
    "inspect_fixture": "Read the GNOME test fixture's accessible UI tree.",
    "activate_fixture": "Activate the Codex test button and verify the application changes.",
    "capture_fixture": "Return a PipeWire frame from the isolated Wayland desktop.",
}


def text_content(value):
    return [{"type": "inputText", "text": json.dumps(value)}]


def image_content(png):
    return [{"type": "inputImage", "imageUrl": "data:image/png;base64," + base64.b64encode(png).decode()}]


def call_item(index, name, arguments):
    return {"type": "function_call", "id": f"item_desktop_{index}",
            "call_id": f"call_desktop_{index}", "name": name, "arguments": json.dumps(arguments)}


def message_item(text):
    return {"type": "message", "id": "msg_desktop_done", "role": "assistant",
            "content": [{"type": "output_text", "text": text}]}


def tool_output(body, index):
    output = next(item["output"] for item in body["input"] if item.get("type") == "function_call_output"
                  and item["call_id"] == f"call_desktop_{index}")
    return json.loads(output if isinstance(output, str) else output[0]["text"])


@contextmanager
def scripted_home(choose_item):
    class ScriptedModel(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                item = choose_item(body)
            except Exception as error:
                self.send_error(400, str(error))
                return
            response_id = "resp_" + item["id"]
            events = [{"type": "response.created", "response": {"id": response_id}},
                      {"type": "response.output_item.done", "item": item},
                      {"type": "response.completed", "response": {"id": response_id}}]
            content = "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    with HTTPServer(("127.0.0.1", 0), ScriptedModel) as server, TemporaryDirectory() as directory:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        config_dir = Path(directory)
        (config_dir / "config.toml").write_text(
            'model_provider = "fixture"\nmodel = "gpt-5.4"\n'
            'check_for_update_on_startup = false\n'
            '[model_providers.fixture]\nname = "fixture"\n'
            f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
            'wire_api = "responses"\nsupports_websockets = false\n'
            'request_max_retries = 0\nstream_max_retries = 0\n'
        )
        try:
            yield config_dir
        finally:
            server.shutdown()
            worker.join()


def run_app_server_test(binary, dispatch, *, scoped_button=None):
    requests = []
    calls = []
    tool_names = list(TOOLS)

    def choose_item(body):
        index = len(requests)
        requests.append(body)
        if index > len(tool_names):
            raise RuntimeError("Unexpected model request")
        if index == len(tool_names):
            return message_item("The native desktop test is complete.")
        name = tool_names[index]
        arguments = {}
        if name == "activate_fixture" and scoped_button is not None:
            handle, = [node["button"] for node in tool_output(body, 0)
                       if node["name"] == scoped_button and "button" in node]
            arguments["button"] = handle
        return call_item(index, name, arguments)

    def dispatch_checked(name, arguments):
        required = {"button"} if scoped_button is not None and name == "activate_fixture" else set()
        if name not in TOOLS or set(arguments) != required:
            raise RuntimeError(f"Unexpected fixture tool or arguments: {name}")
        calls.append(name)
        return dispatch(name, arguments) if scoped_button is not None else dispatch(name)

    definitions = [
        function(name, description, {"button": {"type": "string"}} if scoped_button is not None
                 and name == "activate_fixture" else None)
        for name, description in TOOLS.items()
    ]

    with scripted_home(choose_item) as config_dir:
        try:
            with AppServer(binary, config_dir) as codex:
                codex.run_turn(
                    config_dir, "Inspect, operate and capture the native GTK test application.",
                    definitions, dispatch_checked,
                )
        except Exception:
            print((config_dir / "app-server.stderr").read_text()[-5000:])
            raise

    if calls != tool_names or len(requests) != len(tool_names) + 1:
        raise RuntimeError(f"Wrong Codex tool sequence: {calls}")
    initial_tools = {item.get("name") for item in requests[0].get("tools", [])}
    if not set(tool_names).issubset(initial_tools):
        raise RuntimeError("Native dynamic tools were not advertised to the model")
    final_inputs = requests[-1]["input"]
    outputs = [item for item in final_inputs if item.get("type") == "function_call_output"]
    if {item["call_id"] for item in outputs} != {f"call_desktop_{i}" for i in range(len(tool_names))}:
        raise RuntimeError("Codex did not forward all native tool results")
    image = next(item for item in outputs if item["call_id"] == "call_desktop_2")["output"][0]
    if image["type"] != "input_image" or not image["image_url"].startswith("data:image/png;base64,"):
        raise RuntimeError("Codex did not forward a native PNG as image input")
    if scoped_button is not None:
        print("PASS: installed Codex returned the scoped button handle and received the exact window PNG", flush=True)
    else:
        print("PASS: installed Codex routed native UI inspection, action and PNG capture to the test model", flush=True)
