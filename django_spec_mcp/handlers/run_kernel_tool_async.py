from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django_service_specs import DispatchError, FileResult, ServiceError, adispatch

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.answer_mapped_exception import answer_mapped_exception
from django_spec_mcp.handlers.bound_unpaginated_rows import bound_unpaginated_rows
from django_spec_mcp.handlers.caller_arguments import caller_arguments
from django_spec_mcp.handlers.denial_as_tool_error import denial_as_tool_error
from django_spec_mcp.handlers.exception_handler_for import exception_handler_for
from django_spec_mcp.handlers.found_no_row import found_no_row
from django_spec_mcp.handlers.not_found_result import not_found_result
from django_spec_mcp.handlers.on_the_wire import on_the_wire
from django_spec_mcp.handlers.page_request import page_request
from django_spec_mcp.handlers.present_kernel_result import present_kernel_result
from django_spec_mcp.handlers.raw_values_request import raw_values_request
from django_spec_mcp.handlers.tool_refusal_scene import tool_refusal_scene
from django_spec_mcp.handlers.tool_result import tool_result
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


async def run_kernel_tool_async(
    binding: KernelToolBinding,
    params: dict[str, Any],
    arguments: dict[str, Any],
    admission: KernelAdmission,
    prior: ResolvedInput,
    context: MCPCallContext,
    otel_span: Any,
    show_uncut: Callable[[Any], None],
) -> dict[str, Any] | JsonRpcError:
    """Async sibling of ``run_kernel_tool``, through ``adispatch``."""
    sent = caller_arguments(params, prior, context)
    dispatched, page = page_request(binding, arguments, context.config)
    if found_no_row(admission):
        return not_found_result(binding).to_dict()
    try:
        dispatched, projection = raw_values_request(binding, dispatched, admission)
        result = await adispatch(
            binding.spec,
            principal=admission.principal,
            grant=admission.grant,
            seeds=admission.seeds,
            arguments=dispatched,
            pool_seeds=context.pool_seeds,
            unknown_arguments=binding.unknown_arguments,
            progress=context.progress,
            call_context=admission.call_context,
        )
    except Exception as exc:
        handler = exception_handler_for(exc, context.exception_map)
        if handler is not None:
            answer: ToolResult = await acall(
                answer_mapped_exception,
                handler,
                exc,
                tool=binding.name,
                arguments=sent,
                config=context.config,
                span=otel_span,
            )
            return answer.to_dict()
        denied = denial_as_tool_error(exc, binding, context.config)
        if denied is not None:
            return denied.to_dict()
        if not isinstance(exc, DispatchError | ServiceError):
            raise
        scene = tool_refusal_scene(
            binding, arguments, prior, context, otel_span, admission.call_context
        )
        return on_the_wire(answer_kernel_refusal(exc, scene))
    if result.kind == "not_found":
        return not_found_result(binding).to_dict()
    bounded = await acall(
        bound_unpaginated_rows,
        binding,
        result,
        page,
        context.config,
        sent=sent,
        exception_map=context.exception_map,
        span=otel_span,
    )
    if isinstance(bounded, ToolResult):
        return bounded.to_dict()
    payload: Any = await acall(
        present_kernel_result,
        binding,
        bounded,
        page,
        projection=projection,
        arguments=arguments,
        sent=sent,
        config=context.config,
        conventions=context.conventions,
        exception_map=context.exception_map,
        tools=context.tools,
        caller_hooks=context.caller_hooks,
        call_context=admission.call_context,
        span=otel_span,
        show_uncut=show_uncut,
    )
    if isinstance(payload, ToolResult):
        return payload.to_dict()
    if isinstance(payload, FileResult):
        answer = await acall(tool_result, binding, payload, config=context.config)
        return answer.to_dict()
    return tool_result(binding, payload, config=context.config).to_dict()


__all__ = ["run_kernel_tool_async"]
