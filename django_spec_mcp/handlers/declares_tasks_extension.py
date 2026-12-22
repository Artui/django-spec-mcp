from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID


def declares_tasks_extension(context: MCPCallContext) -> bool:
    """Whether *this request* declared the tasks extension."""
    extensions: Any = context.client_capabilities.get("extensions")
    return isinstance(extensions, dict) and TASKS_EXTENSION_ID in extensions


__all__ = ["declares_tasks_extension"]
