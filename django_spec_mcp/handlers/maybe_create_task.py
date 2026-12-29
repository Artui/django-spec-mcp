from __future__ import annotations

from typing import Any

from django_spec_mcp._compat.span import span
from django_spec_mcp.elicitation.can_ask_client import can_ask_client
from django_spec_mcp.handlers.admit_task_call import admit_task_call
from django_spec_mcp.handlers.runs_inline import runs_inline
from django_spec_mcp.handlers.task_refusal import task_refusal
from django_spec_mcp.handlers.types.admitted_call import AdmittedCall
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import span_attrs
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.task import Task
from django_spec_mcp.tasks.create_task import create_task
from django_spec_mcp.types.result_type import ResultType


def maybe_create_task(
    binding: Any,
    arguments: dict[str, Any],
    context: MCPCallContext,
    *,
    admitted: AdmittedCall | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | JsonRpcError | None:
    """Answer a tool call with a task handle, if this call should get one."""
    if runs_inline(binding, context):
        return None

    refused = task_refusal(binding, context)
    if refused is not None:
        return refused
    store: Any = context.tasks
    executor: Any = context.task_executor

    with span("mcp.tools.call", attributes=span_attrs(binding.name, context)):
        answer, arguments, carried = admit_task_call(
            binding, arguments, context, admitted=admitted, params=params
        )
        if answer is not None:
            return answer
        sent = {**((params or {}).get("arguments") or {}), **carried}
        task: Task = create_task(
            store=store,
            executor=executor,
            tool_name=binding.name,
            arguments=arguments,
            sent_arguments=sent if binding.server_arguments.names() else None,
            token=context.token,
            ttl_ms=context.config.task_ttl_ms,
            poll_interval_ms=context.config.task_poll_interval_ms,
            can_elicit=can_ask_client(context.client_capabilities),
        )
    return {"resultType": ResultType.TASK.value, **task.to_dict()}


__all__ = ["maybe_create_task"]
