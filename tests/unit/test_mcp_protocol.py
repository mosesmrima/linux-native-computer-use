import json

import pytest

from desktop_control.mcp_protocol import (
    INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, LATEST_VERSION, METHOD_NOT_FOUND, PARSE_ERROR,
    McpProtocol, Tool, ToolFailure, decode_line, encode, from_codex_items,
)

ECHO = Tool("echo", "Echo text", {"text": {"type": "string"}, "times": {"type": "integer"}}, required=("text",),
            read_only=True)
BOOM = Tool("boom", "Always fails internally")
SOFT = Tool("soft", "Fails in a way the model can fix")


class FakeBackend:
    def __init__(self):
        self.calls = []

    def tools(self):
        return (ECHO, BOOM, SOFT)

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "boom":
            raise RuntimeError("secret internal detail")
        if name == "soft":
            raise ToolFailure("try again")
        return [{"type": "text", "text": arguments["text"] * arguments.get("times", 1)}]


@pytest.fixture
def protocol():
    return McpProtocol(FakeBackend(), name="test", version="1.2.3", instructions="be careful")


def request(method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def test_initialize_negotiates_supported_version(protocol):
    result = protocol.handle(request("initialize", {"protocolVersion": "2025-03-26"}))["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"] == {"name": "test", "version": "1.2.3"}
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["instructions"] == "be careful"


def test_initialize_falls_back_to_latest_for_unknown_version(protocol):
    result = protocol.handle(request("initialize", {"protocolVersion": "1999-01-01"}))["result"]
    assert result["protocolVersion"] == LATEST_VERSION


def test_initialized_notification_has_no_response(protocol):
    assert protocol.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert protocol.initialized


def test_ping(protocol):
    assert protocol.handle(request("ping")) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_tools_list_exposes_schema_and_annotations(protocol):
    tools = protocol.handle(request("tools/list"))["result"]["tools"]
    echo = next(tool for tool in tools if tool["name"] == "echo")
    assert echo["inputSchema"]["required"] == ["text"]
    assert echo["inputSchema"]["additionalProperties"] is False
    assert echo["annotations"]["readOnlyHint"] is True


def test_tools_call_success(protocol):
    result = protocol.handle(request("tools/call", {"name": "echo", "arguments": {"text": "ab", "times": 2}}))
    assert result["result"] == {"content": [{"type": "text", "text": "abab"}], "isError": False}


@pytest.mark.parametrize("arguments, message", [
    ({}, "Missing argument"),
    ({"text": "a", "extra": 1}, "Unknown argument"),
    ({"text": 5}, "must be of type string"),
    ({"text": "a", "times": True}, "must be of type integer"),
    ([], "must be an object"),
])
def test_tools_call_validation_errors_are_tool_errors(protocol, arguments, message):
    result = protocol.handle(request("tools/call", {"name": "echo", "arguments": arguments}))["result"]
    assert result["isError"] is True
    assert message in result["content"][0]["text"]
    assert protocol.backend.calls == []


def test_tool_failure_is_reported_to_model(protocol):
    result = protocol.handle(request("tools/call", {"name": "soft"}))["result"]
    assert result == {"content": [{"type": "text", "text": "try again"}], "isError": True}


def test_internal_errors_do_not_leak_details(protocol):
    logged = []
    protocol.log = logged.append
    response = protocol.handle(request("tools/call", {"name": "boom"}))
    assert response["error"]["code"] == INTERNAL_ERROR
    assert "secret" not in response["error"]["message"]
    assert "secret" in logged[0]


def test_unknown_tool_is_invalid_params(protocol):
    assert protocol.handle(request("tools/call", {"name": "nope"}))["error"]["code"] == INVALID_PARAMS


def test_unknown_method(protocol):
    assert protocol.handle(request("resources/list"))["error"]["code"] == METHOD_NOT_FOUND


@pytest.mark.parametrize("message", [[], {"id": 1, "method": "ping"}, {"jsonrpc": "1.0", "id": 1}])
def test_invalid_requests(protocol, message):
    assert protocol.handle(message)["error"]["code"] == INVALID_REQUEST


def test_non_object_params(protocol):
    assert protocol.handle(request("tools/list", [1]))["error"]["code"] == INVALID_PARAMS


def test_client_responses_are_ignored(protocol):
    assert protocol.handle({"jsonrpc": "2.0", "id": 9, "result": {}}) is None


def test_decode_and_encode_round_trip():
    message, error = decode_line('{"jsonrpc": "2.0", "id": 1, "method": "ping"}\n')
    assert error is None and message["method"] == "ping"
    _, error = decode_line("{not json")
    assert error["error"]["code"] == PARSE_ERROR
    line = encode({"text": "é"})
    assert line.endswith("\n") and json.loads(line) == {"text": "é"} and "\n" not in line[:-1]


def test_codex_items_become_mcp_content():
    content = from_codex_items([
        {"type": "inputText", "text": "hello"},
        {"type": "inputImage", "imageUrl": "data:image/png;base64,QUJD"},
    ])
    assert content == [{"type": "text", "text": "hello"},
                       {"type": "image", "data": "QUJD", "mimeType": "image/png"}]


@pytest.mark.parametrize("item", [{"type": "inputImage", "imageUrl": "https://example.com/a.png"},
                                  {"type": "audio"}])
def test_unsupported_codex_items(item):
    with pytest.raises(ValueError):
        from_codex_items([item])


def test_non_string_tool_name_is_invalid_params(protocol):
    assert protocol.handle(request("tools/call", {"name": ["echo"]}))["error"]["code"] == INVALID_PARAMS
