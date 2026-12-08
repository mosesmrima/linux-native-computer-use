"""Registry of the operations an agent may run on an approved window.

Each operation is declared once here (or in an ``ops_*.py`` module listed in ``PLUGINS``) and
drives both the shell command (``linux-window <command>``) and the session daemon's dispatch, so a
new capability is one self-contained module. Every operation runs inside a grant: the daemon checks
that the window is still approved before and after it runs.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# Modules that register operations, imported in this order. Add new capability modules here.
PLUGINS: tuple[str, ...] = ("ops_core", "ops_actions", "ops_screenshot")

_TYPES: dict[str, type] = {"str": str, "int": int, "float": float, "bool": bool}


class OperationError(Exception):
    """Invalid operation name or arguments; the message is shown to the agent."""


@dataclass(frozen=True)
class Argument:
    """One argument. Positional unless ``flag`` is set; optional when ``default`` is given."""

    name: str
    help: str
    type: str = "str"
    flag: bool = False
    default: Any = None
    required: bool = True
    stdin: bool = False  # positional text that may be "-" to read standard input
    choices: tuple[Any, ...] | None = None

    def __post_init__(self) -> None:
        if self.type not in _TYPES:
            raise ValueError(f"Unsupported argument type {self.type!r}")


@dataclass(frozen=True)
class Operation:
    name: str  # wire name, e.g. "set_text"
    help: str
    run: Callable[[Any, dict[str, Any]], Any]  # (grant, validated args) -> JSON-serialisable result
    arguments: tuple[Argument, ...] = ()
    mutating: bool = False  # changes the application; may trigger effect verification
    epilog: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def command(self) -> str:
        return self.name.replace("_", "-")


_REGISTRY: dict[str, Operation] = {}
_loaded = False


def register(operation: Operation) -> Operation:
    if operation.name in _REGISTRY:
        raise ValueError(f"Operation {operation.name!r} is already registered")
    _REGISTRY[operation.name] = operation
    return operation


def load() -> dict[str, Operation]:
    """Import every plugin once and return the registry (name -> Operation), in plugin order."""
    global _loaded
    if not _loaded:
        _loaded = True
        for plugin in PLUGINS:
            importlib.import_module(f"{__package__}.{plugin}")
    return _ordered(_REGISTRY)


def _ordered(operations: dict[str, Operation]) -> dict[str, Operation]:
    """Plugin order (PLUGINS), whichever module happened to be imported first; others last."""
    def rank(item: tuple[int, Operation]) -> tuple[int, int]:
        index, operation = item
        module = getattr(operation.run, "__module__", "").rpartition(".")[2]
        return (PLUGINS.index(module) if module in PLUGINS else len(PLUGINS), index)

    ranked = sorted(enumerate(operations.values()), key=rank)
    return {operation.name: operation for _index, operation in ranked}


def get(name: str) -> Operation:
    operation = load().get(name)
    if operation is None:
        raise OperationError(f"Unknown operation: {name}")
    return operation


def validate(operation: Operation, args: Any) -> dict[str, Any]:
    """Check names and types strictly (the daemon trusts nothing from the socket); fill defaults."""
    if not isinstance(args, dict):
        raise OperationError(f"{operation.command} expects an object of arguments")
    known = {argument.name: argument for argument in operation.arguments}
    unknown = set(args) - set(known)
    if unknown:
        raise OperationError(f"{operation.command} does not accept: {', '.join(sorted(unknown))}")
    result: dict[str, Any] = {}
    for name, argument in known.items():
        if name not in args or args[name] is None:
            if argument.required and argument.default is None and not argument.flag:
                raise OperationError(f"{operation.command} requires {name}")
            result[name] = argument.default
            continue
        value = args[name]
        expected = _TYPES[argument.type]
        # bool is an int subclass; never accept it where a number is expected, or vice versa.
        if isinstance(value, bool) != (expected is bool) or not isinstance(value, expected):
            if expected is float and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            else:
                raise OperationError(f"{operation.command}: {name} must be {argument.type}")
        if argument.choices is not None and value not in argument.choices:
            raise OperationError(f"{operation.command}: {name} must be one of {', '.join(map(str, argument.choices))}")
        result[name] = value
    return result
