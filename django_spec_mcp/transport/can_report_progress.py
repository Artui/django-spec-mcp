from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.resolve_tool_call import resolve_tool_call
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


def can_report_progress(params: dict[str, Any], context: MCPCallContext) -> bool:
    """Whether this ``tools/call`` can emit progress; asks no hook once the gate has answered."""
    return not isinstance(resolve_tool_call(params, context), JsonRpcError)


__all__ = ["can_report_progress"]
