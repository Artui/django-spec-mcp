from __future__ import annotations

from django.core.exceptions import PermissionDenied

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.denial_result import denial_result
from django_spec_mcp.handlers.denies_as_tool_errors import denies_as_tool_errors
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def denial_as_tool_error(
    exc: Exception, binding: KernelToolBinding, config: MCPConfig
) -> ToolResult | None:
    """Django's ``PermissionDenied`` as the ``permission_denied`` result, on a tool answering so."""
    if isinstance(exc, PermissionDenied) and denies_as_tool_errors(binding, config):
        return denial_result(exc)
    return None


__all__ = ["denial_as_tool_error"]
