from __future__ import annotations

from dataclasses import replace
from typing import Any

from django_spec_mcp.handlers.declares_tasks_extension import declares_tasks_extension
from django_spec_mcp.handlers.missing_capability_error import missing_capability_error
from django_spec_mcp.handlers.owned_task import owned_task
from django_spec_mcp.handlers.resolve_task_id import resolve_task_id
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.types.task_answer import TaskAnswer
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.tasks.utils import input_request_key
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.task_status import TaskStatus


def read_task_answer(
    params: dict[str, Any] | None, context: MCPCallContext
) -> TaskAnswer | JsonRpcError:
    """The answers ``params`` send, against the task they name; it writes nothing."""
    if not declares_tasks_extension(context):
        return missing_capability_error()
    task_id: str | JsonRpcError = resolve_task_id(params)
    if isinstance(task_id, JsonRpcError):
        return task_id
    assert isinstance(params, dict)  # noqa: S101 — resolve_task_id proved it

    responses: Any = params.get("inputResponses")
    if not isinstance(responses, dict):
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS,
            "'inputResponses' is required and must be an object keyed by request id",
        )

    owned = owned_task(task_id, context)
    if isinstance(owned, JsonRpcError):
        return owned
    store, record = owned

    if record.status is not TaskStatus.INPUT_REQUIRED:
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS,
            f"Task {task_id!r} is not awaiting input (status: {record.status.value}).",
        )

    outstanding: dict[str, Any] = record.task.input_requests or {}
    accepted: dict[str, Any] = {k: v for k, v in responses.items() if k in outstanding}
    merged: dict[str, Any] = {**record.input_responses, **accepted}
    asked: str = input_request_key(record.input_round)
    return TaskAnswer(
        store=store,
        record=replace(record, input_responses=merged),
        accepted=accepted,
        remaining={k: v for k, v in outstanding.items() if k not in merged},
        resumes=record.input_round >= 1 and set(outstanding) == {asked} and asked in accepted,
    )


__all__ = ["read_task_answer"]
