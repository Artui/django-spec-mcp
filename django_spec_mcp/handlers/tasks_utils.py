from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.handlers.types.context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.tasks.types.task_record import TaskRecord
from django_spec_mcp.tasks.types.task_store import TaskStore
from django_spec_mcp.tasks.utils import input_request_key
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.task_status import TaskStatus
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID


@dataclass(frozen=True)
class TaskAnswer:
    """What one ``tasks/update`` gives its task, read and not yet written: ``record`` holds the
    answers so far, and ``resumes`` is whether they answer the question the task's run asked."""

    store: TaskStore
    record: TaskRecord
    accepted: dict[str, Any]
    remaining: dict[str, Any]
    resumes: bool


def declares_tasks_extension(context: MCPCallContext) -> bool:
    """Whether *this request* declared the tasks extension."""
    extensions: Any = context.client_capabilities.get("extensions")
    return isinstance(extensions, dict) and TASKS_EXTENSION_ID in extensions


def missing_capability_error() -> JsonRpcError:
    """The ``-32021`` a non-declaring client gets from anything task-shaped."""
    return JsonRpcError(
        JsonRpcErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY,
        "Missing required client capability",
        data={"requiredCapabilities": {"extensions": {TASKS_EXTENSION_ID: {}}}},
    )


def unknown_task_error(task_id: Any) -> JsonRpcError:
    """The one answer for "no such task", whatever the real reason."""
    return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, f"Unknown task: {task_id!r}")


def resolve_task_id(params: dict[str, Any] | None) -> str | JsonRpcError:
    if not isinstance(params, dict):
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "params must be an object")
    task_id: Any = params.get("taskId")
    if not isinstance(task_id, str) or not task_id:
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS, "'taskId' is required and must be a string"
        )
    return task_id


def owned_by_caller(record: TaskRecord, context: MCPCallContext) -> bool:
    """Whether the calling principal is the one the task was created for."""
    return record.principal_id == principal_for_token(context.token)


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


__all__ = [
    "TaskAnswer",
    "declares_tasks_extension",
    "missing_capability_error",
    "owned_by_caller",
    "owned_task",
    "read_task_answer",
    "resolve_task_id",
    "unknown_task_error",
]
