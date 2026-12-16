from __future__ import annotations

from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any

from django.http import StreamingHttpResponse
from django_service_specs import ProgressReporter

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.kernel_utils import (
    AdmittedCall,
    admit_kernel_tool_call,
    tool_call_context,
    tool_named,
)
from django_spec_mcp.handlers.resolve_call_input import resolve_call_input
from django_spec_mcp.handlers.runs_inline import runs_inline
from django_spec_mcp.handlers.types.context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    apply_tool_server_arguments,
    forbidden,
    judge_tool_permissions,
    resolve_bound,
    run_with_deadline,
    time_left,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.transport.response_stream import build_response_stream
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.progress_token_meta_key import PROGRESS_TOKEN_META_KEY


def progress_token(params: Any) -> str | int | None:
    """The token by which a client asked to hear about this request's progress."""
    if not isinstance(params, dict):
        return None
    meta: Any = params.get("_meta")
    if not isinstance(meta, dict):
        return None
    token: Any = meta.get(PROGRESS_TOKEN_META_KEY)
    if isinstance(token, bool) or not isinstance(token, str | int):
        return None
    return token


def can_report_progress(params: Any, context: MCPCallContext) -> bool:
    """Whether this ``tools/call`` can emit progress; asks no hook once the gate has answered."""
    return _tool_binding(params, context) is not None


def preflight_admission(
    method: str, params: Any, context: MCPCallContext
) -> JsonRpcError | AdmittedCall | None:
    """Run a tool's permission stack *before* deciding to stream, on the arguments it runs with."""
    if method != "tools/call" or not isinstance(params, dict):
        return None
    binding = _tool_binding(params, context)
    if binding is None:
        return None
    allowed, required_scopes = judge_tool_permissions(binding, context)
    if not allowed:
        return forbidden(required_scopes)
    arguments: Any = params.get("arguments")
    sent: dict[str, Any] = arguments if isinstance(arguments, dict) else {}
    dispatched = tool_call_context(binding, context)
    laid = apply_tool_server_arguments(binding, sent, dispatch_context=dispatched)
    answers: dict[str, Any] = params if arguments is None or sent is arguments else {}
    prior = resolve_call_input(binding, answers, laid, context)
    merged = apply_tool_server_arguments(binding, prior.arguments, dispatch_context=dispatched)
    admission = admit_kernel_tool_call(binding, merged, context, dispatched)
    if isinstance(admission, JsonRpcError):
        return JsonRpcError(JsonRpcErrorCode.FORBIDDEN, "Insufficient permission")
    return AdmittedCall(prior=prior, arguments=merged, admission=admission)


async def preflight_in_time(
    params: dict[str, Any], context: MCPCallContext
) -> JsonRpcError | AdmittedCall | None:
    """``preflight_admission`` in a thread, an inline call's within the tool's own deadline."""
    binding = _tool_binding(params, context)
    asked = acall(preflight_admission, "tools/call", params, context)
    if not runs_inline(binding, context):
        return await asked
    deadline = resolve_bound(binding.dispatch_timeout, context.config.dispatch_timeout)
    started = monotonic()
    try:
        return await run_with_deadline(asked, time_left(deadline, context))
    finally:
        context.entries.spent += monotonic() - started


def _tool_binding(params: dict[str, Any], context: MCPCallContext) -> Any:
    """The binding a ``tools/call`` names to this caller, or ``None`` if it names none."""
    name: Any = params.get("name")
    if not isinstance(name, str):
        return None
    return tool_named(name, context)


def stream_with_progress(
    *,
    dispatch: Callable[[ProgressReporter], Awaitable[Any]],
    request_id: Any,
    token: str | int,
    context: MCPCallContext,
) -> StreamingHttpResponse:
    """Answer this request with a progress-carrying SSE stream."""
    return build_response_stream(
        dispatch=dispatch,
        request_id=request_id,
        progress_token=token,
        max_notifications=context.config.max_progress_notifications,
    )


__all__ = [
    "can_report_progress",
    "preflight_admission",
    "preflight_in_time",
    "progress_token",
    "stream_with_progress",
]
