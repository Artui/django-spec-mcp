from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.declares_tasks_extension import declares_tasks_extension
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.types.task_policy import TaskPolicy


def runs_inline(binding: Any, context: MCPCallContext) -> bool:
    """Whether a call runs in its own request: no task is made of it, and none is required."""
    policy: TaskPolicy = getattr(binding, "task_policy", TaskPolicy.FORBIDDEN)
    if context.in_task_worker or policy is TaskPolicy.FORBIDDEN:
        return True
    if policy is TaskPolicy.REQUIRED:
        return False
    return (
        context.tasks is None
        or context.task_executor is None
        or not declares_tasks_extension(context)
    )


__all__ = ["runs_inline"]
