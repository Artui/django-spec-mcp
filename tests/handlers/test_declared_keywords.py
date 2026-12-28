from __future__ import annotations

import functools
from typing import Any

import pytest

from django_spec_mcp.handlers.declared_keywords import declared_keywords


def _names_both(exc: Exception, *, tool: str, arguments: Any) -> None: ...


@functools.wraps(_names_both)
def _forwards(*args: Any, **kwargs: Any) -> None: ...


@functools.wraps(_names_both)
def _takes_one(exc: Exception) -> None: ...


@functools.wraps(_forwards)
def _forwards_twice(exc: Exception, **kwargs: Any) -> None: ...


def _catch_all(exc: Exception, **kwargs: Any) -> None: ...


def _first_is_tool(tool: Exception, arguments: Any = None) -> None: ...


@functools.wraps(_first_is_tool)
def _forwards_first_is_tool(*args: Any, **kwargs: Any) -> None: ...


def _by_place_only(exc: Exception, tool: str = "", /) -> None: ...


class _Handler:
    def __call__(self, exc: Exception, tool: str) -> None: ...


def _forwarding(fn: Any) -> Any:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    return wrapper


class _Decorated:
    @_forwarding
    def __call__(self, exc: Exception, *, tool: str, arguments: Any) -> None: ...

    @_forwarding
    def first_is_tool(self, tool: Exception, arguments: Any = None) -> None: ...

    def gathers_places(*args: Any, tool: str) -> None: ...


class _DecoratorClass:
    def __init__(self, fn: Any) -> None:
        functools.update_wrapper(self, fn)

    def __call__(self, *args: Any, **kwargs: Any) -> None: ...


class _DecoratorClassTakingOne(_DecoratorClass):
    def __call__(self, exc: Exception) -> None: ...


class _DecoratedDecoratorClass(_DecoratorClass):
    @_forwarding
    def __call__(self, exc: Exception, **kwargs: Any) -> None: ...


def _wraps_itself(exc: Exception, *, tool: str, **kwargs: Any) -> None: ...


_wraps_itself.__wrapped__ = _wraps_itself  # ty: ignore[unresolved-attribute]


def _bad_signature(exc: Exception, tool: str) -> None: ...


_bad_signature.__signature__ = "none"  # ty: ignore[unresolved-attribute]


BOTH = {"tool", "arguments"}


@pytest.mark.parametrize(
    ("fn", "named"),
    [
        pytest.param(_names_both, BOTH, id="named"),
        pytest.param(_forwards, BOTH, id="a-wrapper-that-forwards"),
        pytest.param(_forwards_twice, BOTH, id="two-wrappers-that-forward"),
        pytest.param(_takes_one, set(), id="a-wrapper-that-takes-one"),
        pytest.param(_catch_all, set(), id="a-catch-all-names-nothing"),
        pytest.param(_first_is_tool, {"arguments"}, id="the-first-is-the-exception"),
        pytest.param(_forwards_first_is_tool, {"arguments"}, id="the-first-behind-a-wrapper"),
        pytest.param(_by_place_only, set(), id="positional-only"),
        pytest.param(_Handler(), {"tool"}, id="an-instance"),
        pytest.param(_Decorated(), BOTH, id="an-instance-behind-a-wrapper"),
        pytest.param(_Decorated().first_is_tool, {"arguments"}, id="a-method-behind-a-wrapper"),
        pytest.param(_Decorated().gathers_places, {"tool"}, id="a-method-that-gathers-places"),
        pytest.param(_DecoratorClass(_names_both), BOTH, id="a-decorator-class"),
        pytest.param(_DecoratorClassTakingOne(_names_both), set(), id="a-decorator-class-of-one"),
        pytest.param(_DecoratedDecoratorClass(_names_both), BOTH, id="a-decorated-decorator-class"),
        pytest.param(
            _DecoratorClass(_Decorated().first_is_tool),
            {"arguments"},
            id="a-decorator-class-over-a-method",
        ),
        pytest.param(_forwarding(_DecoratorClass(_names_both)), BOTH, id="over-a-decorator-class"),
        pytest.param(functools.partial(_names_both), BOTH, id="a-partial"),
        pytest.param(_wraps_itself, {"tool"}, id="a-cycle"),
        pytest.param(_bad_signature, set(), id="a-signature-that-is-none"),
        pytest.param(dict.fromkeys, set(), id="a-builtin"),
        pytest.param(vars, set(), id="a-builtin-with-no-signature"),
    ],
)
def test_a_keyword_is_declared_where_a_call_would_reach_it(fn: Any, named: set[str]) -> None:
    assert declared_keywords(fn) & BOTH == named
