from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.declares_tasks_extension import declares_tasks_extension
from django_spec_mcp.handlers.missing_capability_error import missing_capability_error
from django_spec_mcp.handlers.runs_inline import runs_inline
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def task_refusal(binding: Any, context: MCPCallContext) -> JsonRpcError | None:
    """The answer to a call that only a task could run and that cannot have one."""
    if runs_inline(binding, context):
        return None
    if context.tasks is None or context.task_executor is None:
        return JsonRpcError(
            JsonRpcErrorCode.INTERNAL_ERROR,
            f"Tool {binding.name!r} is registered to run only as a task, but this "
            "server has no task store and executor configured. Pass task_store= "
            "and task_executor= to MCPServer(...), or relax the tool's task_policy.",
        )
    return None if declares_tasks_extension(context) else missing_capability_error()


__all__ = ["task_refusal"]
