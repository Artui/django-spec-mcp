from __future__ import annotations

from django_spec_mcp.handlers.ask_call_context_base import ask_call_context_base
from django_spec_mcp.handlers.ask_in_time import ask_in_time
from django_spec_mcp.handlers.carry_token import carry_token
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


async def base_in_time(context: MCPCallContext) -> bool:
    """Ask ``call_context_base`` once, a late answer never kept; ``False`` past the deadline."""
    hook = context.caller_hooks.call_context_base
    slot = context.entries
    if hook is not None and slot.answer is None:
        request = carry_token(context.http_request, context.token)
        try:
            slot.answer = await ask_in_time(
                context, ask_call_context_base, hook, request, context.token
            )
        except TimeoutError:
            return False
    return True


__all__ = ["base_in_time"]
