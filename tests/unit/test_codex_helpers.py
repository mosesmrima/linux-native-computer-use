import pytest

from desktop_control.codex import _toml_value, function


def test_function_schema_is_strict():
    tool = function("press", "Press", {"button": {"type": "string"}})
    assert tool["inputSchema"] == {"type": "object", "properties": {"button": {"type": "string"}},
                                   "required": ["button"], "additionalProperties": False}


def test_toml_values():
    assert _toml_value({"a": [1, True, "x"]}) == '{"a" = [1, true, "x"]}'
    assert _toml_value("é") == '"é"'
    with pytest.raises(ValueError):
        _toml_value(None)
    with pytest.raises(ValueError):
        _toml_value(float("nan"))
