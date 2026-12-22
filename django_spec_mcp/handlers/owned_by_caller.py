from __future__ import annotations

from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.tasks.types.task_record import TaskRecord


def owned_by_caller(record: TaskRecord, context: MCPCallContext) -> bool:
    """Whether the calling principal is the one the task was created for."""
    return record.principal_id == principal_for_token(context.token)


__all__ = ["owned_by_caller"]
