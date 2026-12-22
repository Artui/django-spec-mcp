from __future__ import annotations

from django_spec_mcp.handlers.answer_operation_conditions import answer_operation_conditions
from django_spec_mcp.handlers.declares_operation_conditions import declares_operation_conditions
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.unavailable_tools import unavailable_tools
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def offered_tools(
    bindings: list[KernelToolBinding], context: MCPCallContext
) -> tuple[list[KernelToolBinding], bool]:
    """``(the bindings to list, whether any condition was asked of this caller)``."""
    answers, asked = answer_operation_conditions(bindings, context)
    return [binding for binding, unmet in answers if unmet is None], asked


__all__ = ["declares_operation_conditions", "offered_tools", "unavailable_tools"]
