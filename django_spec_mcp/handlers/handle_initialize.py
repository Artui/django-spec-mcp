from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.build_capabilities import build_capabilities
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.build_server_info import build_server_info
from django_spec_mcp.protocol.types.implementation import Implementation
from django_spec_mcp.protocol.types.initialize_params import InitializeParams
from django_spec_mcp.protocol.types.initialize_result import InitializeResult
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def handle_initialize(
    params: dict[str, Any] | None,
    context: MCPCallContext,
) -> InitializeResult | JsonRpcError:
    """Handle the MCP ``initialize`` request."""
    if not isinstance(params, dict):
        return JsonRpcError(
            code=JsonRpcErrorCode.INVALID_PARAMS,
            message="initialize params must be an object",
        )

    parsed: InitializeParams = InitializeParams.from_payload(params)
    supported: tuple[str, ...] = context.config.legacy_protocol_versions
    if not supported:
        return JsonRpcError(
            code=JsonRpcErrorCode.INVALID_PARAMS,
            message=(
                "This server no longer serves the initialize handshake. It supports "
                f"{', '.join(context.config.protocol_versions)}, which carry per-request "
                "metadata instead of negotiating. Send server/discover."
            ),
        )
    chosen: str = parsed.protocol_version if parsed.protocol_version in supported else supported[0]

    server_info: Implementation | None = context.server_info
    if server_info is None:
        server_info = build_server_info()
    return InitializeResult(
        protocol_version=chosen,
        capabilities=build_capabilities(context, modern=False),
        server_info=server_info,
        instructions=context.instructions,
    )


__all__ = ["build_capabilities", "handle_initialize"]
