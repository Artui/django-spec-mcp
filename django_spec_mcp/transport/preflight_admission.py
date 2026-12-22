from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.admit_kernel_tool_call import admit_kernel_tool_call
from django_spec_mcp.handlers.resolve_call_input import resolve_call_input
from django_spec_mcp.handlers.resolve_tool_call import resolve_tool_call
from django_spec_mcp.handlers.tool_call_context import tool_call_context
from django_spec_mcp.handlers.types.admitted_call import AdmittedCall
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    apply_tool_server_arguments,
    forbidden,
    judge_tool_permissions,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


def preflight_admission(
    method: str, params: Any, context: MCPCallContext
) -> JsonRpcError | dict[str, Any] | AdmittedCall | None:
    """A tool's permission stack asked before streaming; a refusal is its answer, never ``None``."""
    if method != "tools/call" or not isinstance(params, dict):
        return None
    target = resolve_tool_call(params, context)
    if isinstance(target, JsonRpcError):
        return None
    binding, sent = target
    allowed, required_scopes = judge_tool_permissions(binding, context)
    if not allowed:
        return forbidden(required_scopes)
    dispatched = tool_call_context(binding, context)
    laid = apply_tool_server_arguments(binding, sent, dispatch_context=dispatched)
    prior = resolve_call_input(binding, params, laid, context)
    merged = apply_tool_server_arguments(binding, prior.arguments, dispatch_context=dispatched)
    admission = admit_kernel_tool_call(binding, merged, context, dispatched)
    if not isinstance(admission, KernelAdmission):
        return admission
    return AdmittedCall(prior=prior, arguments=merged, admission=admission)


__all__ = ["preflight_admission"]
