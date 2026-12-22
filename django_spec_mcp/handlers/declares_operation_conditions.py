from __future__ import annotations

from collections.abc import Iterable

from django_spec_mcp.handlers.asked_specs import asked_specs
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def declares_operation_conditions(bindings: Iterable[KernelToolBinding]) -> bool:
    """Whether any of ``bindings`` would be asked a condition at all."""
    return any(asked_specs(binding) for binding in bindings)


__all__ = ["declares_operation_conditions"]
