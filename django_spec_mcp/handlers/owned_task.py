from __future__ import annotations

from django_spec_mcp.handlers.owned_by_caller import owned_by_caller
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.unknown_task_error import unknown_task_error
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.tasks.types.task_record import TaskRecord
from django_spec_mcp.tasks.types.task_store import TaskStore


def owned_task(
    task_id: str, context: MCPCallContext
) -> tuple[TaskStore, TaskRecord] | JsonRpcError:
    """The store and the record ``task_id`` names, if the caller owns it."""
    store = context.tasks
    if store is None:
        return unknown_task_error(task_id)
    record: TaskRecord | None = store.get(task_id)
    if record is None or not owned_by_caller(record, context):
        return unknown_task_error(task_id)
    return store, record


__all__ = ["owned_task"]
