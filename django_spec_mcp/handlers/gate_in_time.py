from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.admits_tool import admits_tool
from django_spec_mcp.handlers.ask_in_time import ask_in_time
from django_spec_mcp.handlers.base_in_time import base_in_time
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.observability.get_logger import get_logger

# The name operators already filter on, from before this module was split out.
logger = get_logger("django_spec_mcp.handlers.kernel_utils")


async def gate_in_time(params: Any, context: MCPCallContext) -> bool:
    """Ask the gate about the tool ``params`` name; ``False`` when its base is past the deadline."""
    gate = context.caller_hooks.tool_gate
    name: Any = params.get("name")
    if gate is None or not isinstance(name, str):
        return True
    if not await base_in_time(context):
        return False
    binding = context.tools.get(name)
    admitted = context.entries.admitted
    if binding is not None and name not in admitted:
        asked_under = caller_context(context, name)
        try:
            admitted[name] = await ask_in_time(context, admits_tool, gate, binding, asked_under)
        except TimeoutError:
            logger.exception(
                "tool_gate outlasted the dispatch deadline, so tool %r is hidden from this caller",
                name,
            )
            admitted[name] = False
    return True


__all__ = ["gate_in_time"]
