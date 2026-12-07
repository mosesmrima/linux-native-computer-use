"""Transport-independent Model Context Protocol (MCP) handling.

This module has no desktop dependencies so it can be unit tested anywhere.
It implements the subset of MCP needed by a tools-only server: ``initialize``,
``ping``, ``tools/list`` and ``tools/call``. See
https://modelcontextprotocol.io/specification for the full protocol.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_VERSION = SUPPORTED_VERSIONS[0]

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class ToolFailure(Exception):
    """A tool error the model can read and recover from (reported with ``isError``)."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = False
    destructive: bool = False

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "openWorldHint": False,
            },
        }

    def validate(self, arguments: Any) -> dict[str, Any]:
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolFailure("Tool arguments must be an object")
        unknown = set(arguments) - set(self.properties)
        if unknown:
            raise ToolFailure(f"Unknown argument(s) for {self.name}: {', '.join(sorted(unknown))}")
        missing = [name for name in self.required if name not in arguments]
        if missing:
            raise ToolFailure(f"Missing argument(s) for {self.name}: {', '.join(missing)}")
        for name, value in arguments.items():
            expected = self.properties[name].get("type")
            if not _matches(expected, value):
                raise ToolFailure(f"Argument {name!r} must be of type {expected}")
        return arguments


def _matches(expected: str | None, value: Any) -> bool:
    if expected is None:
        return True
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    types = {"string": str, "boolean": bool, "object": dict, "array": list}
    return isinstance(value, types.get(expected, object))


class ToolBackend(Protocol):
    """What the protocol layer needs from a server implementation."""

    def tools(self) -> Iterable[Tool]: ...

    def call(self, name: str, arguments: dict[str, Any]) -> list[dict[str, Any]]: ...


def text_content(value: Any) -> dict[str, Any]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return {"type": "text", "text": text}


def from_codex_items(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Codex dynamic-tool content items into MCP content blocks."""
    content = []
    for item in items:
        kind = item.get("type")
        if kind == "inputText":
            content.append(text_content(item["text"]))
        elif kind == "inputImage":
            url = item["imageUrl"]
            header, _, data = url.partition(",")
            if not header.startswith("data:") or ";base64" not in header:
                raise ValueError("Only base64 data URLs can be returned as MCP images")
            content.append({"type": "image", "data": data, "mimeType": header[5:].split(";", 1)[0]})
        else:
            raise ValueError(f"Unsupported content item type: {kind}")
    return content


class McpProtocol:
    """Dispatch decoded JSON-RPC messages to a :class:`ToolBackend`."""

    def __init__(self, backend: ToolBackend, *, name: str, version: str, instructions: str = "",
                 log: Callable[[str], None] | None = None):
        self.backend = backend
        self.name = name
        self.version = version
        self.instructions = instructions
        self.log = log or (lambda _message: None)
        self.initialized = False

    def handle(self, message: Any) -> dict[str, Any] | None:
        """Return the response for one message, or ``None`` for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "Expected a JSON-RPC 2.0 message")
        method = message.get("method")
        has_id = "id" in message
        request_id = message.get("id")
        if not isinstance(method, str):
            # A response to a server request; this server sends none.
            return None if not has_id or "result" in message or "error" in message else _error(
                request_id, INVALID_REQUEST, "Missing method")
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return _error(request_id, INVALID_PARAMS, "params must be an object")
        try:
            if method == "initialize":
                return _result(request_id, self._initialize(params))
            if method == "ping":
                return _result(request_id, {})
            if method == "tools/list":
                return _result(request_id, {"tools": [tool.definition() for tool in self.backend.tools()]})
            if method == "tools/call":
                return _result(request_id, self._call(params))
            return _error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
        except _InvalidParams as error:
            return _error(request_id, INVALID_PARAMS, str(error))
        except Exception as error:  # noqa: BLE001 - report, never crash the server loop
            self.log(f"Internal error handling {method}: {error!r}")
            return _error(request_id, INTERNAL_ERROR, "Internal server error")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self.name, "version": self.version},
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        tools = {tool.name: tool for tool in self.backend.tools()}
        if not isinstance(name, str) or name not in tools:
            raise _InvalidParams(f"Unknown tool: {name}")
        try:
            arguments = tools[name].validate(params.get("arguments"))
            content = self.backend.call(name, arguments)
        except ToolFailure as error:
            return {"content": [text_content(str(error))], "isError": True}
        return {"content": content, "isError": False}


class _InvalidParams(ValueError):
    pass


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def decode_line(line: str) -> tuple[Any, dict[str, Any] | None]:
    """Decode one stdio line, returning ``(message, error_response)``."""
    try:
        return json.loads(line), None
    except ValueError:
        return None, _error(None, PARSE_ERROR, "Parse error")


def encode(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
