from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.ask_call_context_base import ask_call_context_base
from django_spec_mcp.handlers.call_context import call_context
from django_spec_mcp.handlers.carry_token import carry_token
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


def caller_context(context: MCPCallContext, action: str) -> dict[str, Any]:
    """The ``call_context`` ``action`` is asked and run under for this request's caller."""
    request = carry_token(context.http_request, context.token)
    slot = context.entries
    if slot.answer is None:
        hook = context.caller_hooks.call_context_base
        slot.answer = ask_call_context_base(hook, request, context.token)
    return call_context(request, action, base=slot.answer)


__all__ = ["caller_context"]
