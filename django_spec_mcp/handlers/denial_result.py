from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django_service_specs import NotPermitted

from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.protocol.types.tool_result import ToolResult


def denial_result(exc: NotPermitted | PermissionDenied) -> ToolResult:
    """The ``permission_denied`` result: the denial's own message, else a generic one."""
    message = exc.message if isinstance(exc, NotPermitted) else str(exc)
    return build_error_tool_result(
        message or "Insufficient permission", error_type="permission_denied"
    )


__all__ = ["denial_result"]
