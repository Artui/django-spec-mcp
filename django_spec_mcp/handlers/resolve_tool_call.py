from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.tool_named import tool_named
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def resolve_tool_call(
    params: dict[str, Any], context: MCPCallContext
) -> tuple[KernelToolBinding, dict[str, Any]] | JsonRpcError:
    """The ``tools/call`` request both transports start from: the binding it names."""
    tool_name: Any = params.get("name")
    if not isinstance(tool_name, str):
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS, "'name' is required and must be a string"
        )

    binding = tool_named(tool_name, context)
    if binding is None:
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, f"Unknown tool: {tool_name!r}")

    arguments_raw: Any = params.get("arguments")
    if arguments_raw is None:
        arguments_raw = {}
    if not isinstance(arguments_raw, dict):
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "'arguments' must be an object")

    return binding, arguments_raw


__all__ = ["resolve_tool_call"]
