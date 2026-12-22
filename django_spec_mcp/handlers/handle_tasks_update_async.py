from __future__ import annotations

from typing import Any

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.handle_tasks_update import handle_tasks_update
from django_spec_mcp.handlers.read_task_answer import read_task_answer
from django_spec_mcp.handlers.tool_call_context import tool_call_context
from django_spec_mcp.handlers.tool_named import tool_named
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import answer_in_time, judge_tool_permissions
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


async def handle_tasks_update_async(
    params: dict[str, Any] | None, context: MCPCallContext
) -> dict[str, Any] | JsonRpcError:
    """``handle_tasks_update``, its hooks asked first: one past the deadline writes nothing."""
    read = await acall(read_task_answer, params, context)
    if isinstance(read, JsonRpcError):
        return read
    if read.resumes:
        late = await answer_in_time(
            context, "tasks/update", _ask_hooks, read.record.tool_name, context
        )
        if late is not None:
            return late
    return await acall(handle_tasks_update, params, context)


def _ask_hooks(name: str, context: MCPCallContext) -> None:
    """Ask what resuming a task of ``name`` asks; ``context`` keeps the answers for it."""
    binding = tool_named(name, context)
    if binding is not None and judge_tool_permissions(binding, context)[0]:
        tool_call_context(binding, context)


__all__ = ["handle_tasks_update_async"]
