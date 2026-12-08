import pytest

from desktop_control import window_ops
from desktop_control.window_ops import Argument, Operation, OperationError, validate


def op(*arguments):
    return Operation("demo_op", "demo", lambda grant, args: args, arguments=arguments)


def test_core_operations_registered_in_plugin_order():
    names = list(window_ops.load())
    assert names[:3] == ["observe", "press", "set_text"]
    assert window_ops.get("set_text").command == "set-text"
    assert window_ops.get("press").mutating and not window_ops.get("observe").mutating


def test_unknown_operation():
    with pytest.raises(OperationError, match="Unknown operation"):
        window_ops.get("rm_rf")


def test_validate_types_defaults_and_extras():
    spec = op(Argument("handle", "h"), Argument("count", "n", type="int", flag=True, default=1),
              Argument("ratio", "r", type="float", flag=True, default=0.5),
              Argument("fast", "f", type="bool", flag=True, default=False),
              Argument("mode", "m", flag=True, default="a", choices=("a", "b")))
    assert validate(spec, {"handle": "x"}) == {"handle": "x", "count": 1, "ratio": 0.5, "fast": False, "mode": "a"}
    assert validate(spec, {"handle": "x", "ratio": 2})["ratio"] == 2.0
    for bad in ({}, {"handle": 1}, {"handle": "x", "count": True}, {"handle": "x", "fast": 1},
                {"handle": "x", "mode": "c"}, {"handle": "x", "extra": 1}, ["handle"]):
        with pytest.raises(OperationError):
            validate(spec, bad)


def test_duplicate_registration_rejected():
    window_ops.load()
    with pytest.raises(ValueError):
        window_ops.register(Operation("observe", "again", lambda g, a: None))


def test_unsupported_argument_type():
    with pytest.raises(ValueError):
        Argument("x", "x", type="bytes")
