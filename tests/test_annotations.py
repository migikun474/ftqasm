"""Type hints must resolve. Python 3.14 evaluates annotations lazily, so a bad one
only fails at import time on 3.11-3.13. This test fails on every version."""

import importlib
import inspect
import pkgutil
import typing

import pytest

import ftqasm


def _modules() -> list[str]:
    return [m.name for m in pkgutil.walk_packages(ftqasm.__path__, "ftqasm.")]


@pytest.mark.parametrize("name", _modules())
def test_type_hints_resolve(name: str) -> None:
    module = importlib.import_module(name)
    for _, obj in inspect.getmembers(module, inspect.isfunction):
        if obj.__module__ == name:
            typing.get_type_hints(obj)
