from __future__ import annotations

import inspect
from collections.abc import Callable
from functools import partial
from types import FunctionType
from typing import Any


def declared_keywords(fn: Callable[..., Any]) -> frozenset[str]:
    """The keywords a call of ``fn`` reaches beside its first argument, by the kernel's rule."""
    asked: Any = fn
    if not (inspect.isroutine(fn) or isinstance(fn, partial | type)):
        asked = fn.__call__
    function = getattr(asked, "__func__", None)
    layer: Any = function if isinstance(function, FunctionType) else asked
    filled = 1 if layer is asked else 2
    named: set[str] = set()
    taken: set[str] = set()
    walked: list[Any] = []
    while layer is not None and not any(layer is seen for seen in walked):
        walked.append(layer)
        try:
            parameters = inspect.signature(layer, follow_wrapped=False).parameters.values()
        except (ValueError, TypeError):
            break
        by_place = [parameter.name for parameter in parameters if parameter.kind in _BY_PLACE]
        taken.update(by_place[:filled])
        named.update(parameter.name for parameter in parameters if parameter.kind in _BY_NAME)
        if not any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters):
            break
        layer = getattr(layer, "__wrapped__", None)
    return frozenset(named - taken)


_BY_PLACE = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
_BY_NAME = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


__all__ = ["declared_keywords"]
