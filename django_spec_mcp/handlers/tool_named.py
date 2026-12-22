from __future__ import annotations

from django_spec_mcp.handlers.admits_tool import admits_tool
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def tool_named(name: str, context: MCPCallContext) -> KernelToolBinding | None:
    """The tool ``name`` is to this caller: ``None`` for one the gate hides as for an unknown."""
    gate = context.caller_hooks.tool_gate
    if gate is None:
        return context.tools.get(name)
    asked_under = caller_context(context, name)
    binding = context.tools.get(name)
    if binding is None:
        return None
    admitted = context.entries.admitted
    if name not in admitted:
        admitted[name] = admits_tool(gate, binding, asked_under)
    return binding if admitted[name] else None


__all__ = ["tool_named"]
