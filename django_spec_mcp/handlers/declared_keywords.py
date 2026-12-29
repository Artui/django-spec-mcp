from __future__ import annotations

import inspect
from collections.abc import Callable
from functools import partial
from types import FunctionType
from typing import Any


def declared_keywords(fn: Callable[..., Any]) -> frozenset[str]:
    """The keywords a call of ``fn`` reaches beside its first argument, by the kernel's rule."""
    named: set[str] = set()
    taken: set[str] = set()
    walked: list[Any] = []
    pending: list[tuple[Any, int]] = [(fn, 1)]
    while pending:
        layer, filled = pending.pop()
        if layer is None or any(layer is seen for seen in walked):
            continue
        walked.append(layer)
        if not (inspect.isroutine(layer) or isinstance(layer, partial | type)):
            pending.append((getattr(layer, "__wrapped__", None), filled))
            layer = layer.__call__
        function = getattr(layer, "__func__", None)
        if isinstance(function, FunctionType):
            layer, filled = function, filled + 1
        try:
            parameters = inspect.signature(layer, follow_wrapped=False).parameters.values()
        except (ValueError, TypeError):
            break
        by_place = [parameter.name for parameter in parameters if parameter.kind in _BY_PLACE]
        taken.update(by_place[:filled])
        named.update(parameter.name for parameter in parameters if parameter.kind in _BY_NAME)
        if not any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters):
            break
        pending.append((getattr(layer, "__wrapped__", None), filled))
    return frozenset(named - taken)


_BY_PLACE = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
_BY_NAME = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


__all__ = ["declared_keywords"]
