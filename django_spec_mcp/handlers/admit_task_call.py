from __future__ import annotations

from typing import Any

from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.admit_kernel_tool_call import admit_kernel_tool_call
from django_spec_mcp.handlers.found_no_row import found_no_row
from django_spec_mcp.handlers.not_found_result import not_found_result
from django_spec_mcp.handlers.refusal_result import refusal_result
from django_spec_mcp.handlers.resolve_call_input import resolve_call_input
from django_spec_mcp.handlers.tool_call_context import tool_call_context
from django_spec_mcp.handlers.types.admitted_call import AdmittedCall
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    apply_tool_server_arguments,
    consume_rate_limits,
    effective_rate_limits,
    forbidden,
    judge_tool_permissions,
    rate_limited,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


def admit_task_call(
    binding: Any,
    arguments: dict[str, Any],
    context: MCPCallContext,
    *,
    admitted: AdmittedCall | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | JsonRpcError | None, dict[str, Any], dict[str, Any]]:
    """Ask what a queued call is asked: the refusal, its arguments, the caller's answers."""
    allowed, required_scopes = judge_tool_permissions(binding, context)
    if not allowed:
        return forbidden(required_scopes), arguments, {}

    prior: ResolvedInput | None = None
    admission: KernelAdmission | JsonRpcError | dict[str, Any]
    if admitted is not None:
        prior, arguments, admission = admitted.prior, admitted.arguments, admitted.admission
    else:
        dispatched = tool_call_context(binding, context)
        if params is not None:
            prior = resolve_call_input(binding, params, arguments, context)
            arguments = apply_tool_server_arguments(
                binding, prior.arguments, dispatch_context=dispatched
            )
        admission = admit_kernel_tool_call(binding, arguments, context, dispatched)
        if not isinstance(admission, KernelAdmission):
            return admission, arguments, {}

    carried = prior.carried if prior is not None else {}
    retry_after: int | None = consume_rate_limits(
        effective_rate_limits(binding, context), context.http_request, context.token
    )
    if retry_after is not None:
        return rate_limited(retry_after), arguments, carried

    if prior is not None and prior.refused_with is not None:
        return refusal_result(prior.refused_with), arguments, carried
    if found_no_row(admission):
        return not_found_result(binding).to_dict(), arguments, carried

    return None, arguments, carried


__all__ = ["admit_task_call"]
