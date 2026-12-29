from __future__ import annotations

from dataclasses import replace
from typing import Any

from django_spec_mcp._compat.span import span
from django_spec_mcp.handlers.admit_task_call import admit_task_call
from django_spec_mcp.handlers.read_task_answer import read_task_answer
from django_spec_mcp.handlers.tool_named import tool_named
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import span_attrs
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.subscriptions.publish_task_status import publish_task_status
from django_spec_mcp.tasks.resume_task import resume_task
from django_spec_mcp.tasks.transition_task import transition_task
from django_spec_mcp.tasks.types.task_record import TaskRecord
from django_spec_mcp.tasks.types.task_store import TaskStore
from django_spec_mcp.tasks.utils import now_iso
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from django_spec_mcp.types.task_status import TaskStatus


def handle_tasks_update(
    params: dict[str, Any] | None,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """Deliver the client's answers to a task, reading it again as it writes."""
    answer = read_task_answer(params, context)
    if isinstance(answer, JsonRpcError):
        return answer
    if answer.resumes:
        return _resume(answer.store, answer.record, answer.accepted, context)

    updated: TaskRecord = answer.record.with_task(
        status=TaskStatus.WORKING if not answer.remaining else TaskStatus.INPUT_REQUIRED,
        input_requests=answer.remaining or None,
        last_updated_at=now_iso(),
        status_message=None if not answer.remaining else answer.record.task.status_message,
    )
    answer.store.save(updated)
    publish_task_status(context.subscriptions, updated)
    return {}


def _resume(
    store: TaskStore,
    record: TaskRecord,
    answered: dict[str, Any],
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """Merge the answer into the task's arguments and queue it again."""
    binding: Any = tool_named(record.tool_name, context)
    arguments: dict[str, Any] = record.arguments
    sent = record.sent_arguments
    if binding is not None:
        answer: Any = next(iter(answered.values()), None)
        params: dict[str, Any] = {"inputResponses": {ELICITATION_KEY: answer}}
        with span("mcp.tools.call", attributes=span_attrs(binding.name, context)):
            refusal, arguments, carried = admit_task_call(
                binding, arguments, context, params=params
            )
        if sent is not None:
            sent = {**sent, **carried}
        if isinstance(refusal, JsonRpcError):
            return refusal
        if refusal is not None:
            transition_task(
                store,
                record.task_id,
                status=TaskStatus.COMPLETED,
                result=refusal,
                broker=context.subscriptions,
            )
            return {}
    resume_task(
        store,
        context.task_executor,
        replace(record, arguments=arguments, sent_arguments=sent),
        broker=context.subscriptions,
    )
    return {}


__all__ = ["handle_tasks_update"]
