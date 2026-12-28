from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any


def declared_keywords(fn: Callable[..., Any]) -> frozenset[str]:
    """The keywords a call of ``fn`` reaches beside its first argument, by the kernel's rule."""
    named: set[str] = set()
    first: set[str] = set()
    layer: Any = fn
    while layer is not None:
        try:
            parameters = list(inspect.signature(layer, follow_wrapped=False).parameters.values())
        except (ValueError, TypeError):
            break
        first.update(parameter.name for parameter in parameters[:1] if parameter.kind in _BY_PLACE)
        named.update(parameter.name for parameter in parameters if parameter.kind in _BY_NAME)
        if not any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters):
            break
        layer = getattr(layer, "__wrapped__", None)
    return frozenset(named - first)


_BY_PLACE = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
_BY_NAME = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


__all__ = ["declared_keywords"]
