from __future__ import annotations

from django_spec_mcp.handlers.admits_tool import admits_tool
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.is_binding_listable import is_binding_listable
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def listable_tool_bindings(context: MCPCallContext) -> list[KernelToolBinding]:
    """Every tool, less those ``tool_gate`` and ``FILTER_LISTINGS_BY_PERMISSIONS`` hide."""
    bindings: list[KernelToolBinding] = list(context.tools.all())
    gate = context.caller_hooks.tool_gate
    if gate is not None:
        bindings = [b for b in bindings if admits_tool(gate, b, caller_context(context, b.name))]
    if context.config.filter_listings_by_permissions:
        bindings = [
            b
            for b in bindings
            if is_binding_listable(
                b,
                context.http_request,
                context.token,
                config=context.config,
                pool_seeds=context.pool_seeds,
                asked_under=caller_context(context, b.name),
            )
        ]
    return bindings


__all__ = ["listable_tool_bindings"]
