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


class _Unreadable:
    __signature__ = "not a signature"

    def __call__(self, exc: Exception) -> None: ...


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
        pytest.param(_Unreadable(), set(), id="no-signature"),
    ],
)
def test_a_keyword_is_declared_where_a_call_would_reach_it(fn: Any, named: set[str]) -> None:
    assert declared_keywords(fn) & BOTH == named
