from __future__ import annotations

import weakref
from copy import deepcopy
from typing import Any

from django.utils.translation import get_language

from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.schema.kernel_tool_output_schema import kernel_tool_output_schema


class OutputSchemaMemo:
    """Each binding's ``kernel_tool_output_schema`` answers, kept while the binding lives.
    By identity, since bindings are unhashable and equal ones may present differently; with no
    lock, since a cold race costs one repeated build and a lock would be held over project code."""

    def __init__(self) -> None:
        self._kept: dict[int, tuple[weakref.ref[KernelToolBinding], dict[Any, Any]]] = {}

    def output_schema(
        self, binding: KernelToolBinding, *, handle_description: str | None, include_total: bool
    ) -> dict[str, Any] | None:
        """The caller's own copy, resolved once per wording, total and active language."""
        schemas = self._schemas_of(binding)
        key = (handle_description, include_total, get_language())
        if key not in schemas:
            schemas[key] = kernel_tool_output_schema(
                binding, handle_description=handle_description, include_total=include_total
            )
        return deepcopy(schemas[key])

    def _schemas_of(self, binding: KernelToolBinding) -> dict[Any, Any]:
        kept, key = self._kept, id(binding)
        held = kept.get(key)
        if held is None:
            held = kept.setdefault(
                key, (weakref.ref(binding, lambda _dead: kept.pop(key, None)), {})
            )
        return held[1]


__all__ = ["OutputSchemaMemo"]
