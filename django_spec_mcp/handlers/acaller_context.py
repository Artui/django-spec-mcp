from __future__ import annotations

from typing import Any

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


async def acaller_context(context: MCPCallContext, action: str) -> dict[str, Any]:
    """``caller_context`` from an event loop, in a thread when there is a hook to ask."""
    if context.caller_hooks.call_context_base is None:
        return caller_context(context, action)
    return await acall(caller_context, context, action)


__all__ = ["acaller_context"]
