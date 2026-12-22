from __future__ import annotations

from django_service_specs import (
    Affordance,
)

from django_spec_mcp.handlers.answer_operation_conditions import answer_operation_conditions
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def unavailable_tools(
    bindings: list[KernelToolBinding], context: MCPCallContext
) -> dict[str, Affordance]:
    """The bindings ``offered_tools`` leaves out, by name, each with the condition that did."""
    answers, _asked = answer_operation_conditions(bindings, context)
    return {binding.name: unmet for binding, unmet in answers if unmet is not None}


__all__ = ["unavailable_tools"]
