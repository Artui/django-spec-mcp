from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


def tool_call_context(binding: Any, context: MCPCallContext) -> dict[str, Any]:
    """The ``call_context`` a ``tools/call`` over the wire runs ``binding`` under."""
    return caller_context(context, binding.name)


__all__ = ["tool_call_context"]
