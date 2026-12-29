from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from django.http import HttpRequest
from django_service_specs import DispatchError, PoolSeeds, ServiceError, dispatch

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.admit_kernel_call import admit_kernel_call
from django_spec_mcp.handlers.admits_tool import admits_tool
from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.answer_mapped_exception import answer_mapped_exception
from django_spec_mcp.handlers.ask_call_context_base import ask_call_context_base
from django_spec_mcp.handlers.bound_unpaginated_rows import bound_unpaginated_rows
from django_spec_mcp.handlers.call_context import call_context
from django_spec_mcp.handlers.copy_request import copy_request
from django_spec_mcp.handlers.denial_as_tool_error import denial_as_tool_error
from django_spec_mcp.handlers.denies_as_tool_errors import denies_as_tool_errors
from django_spec_mcp.handlers.exception_handler_for import exception_handler_for
from django_spec_mcp.handlers.found_no_row import found_no_row
from django_spec_mcp.handlers.impersonation_refusal import impersonation_refusal
from django_spec_mcp.handlers.not_found_result import not_found_result
from django_spec_mcp.handlers.page_request import page_request
from django_spec_mcp.handlers.present_kernel_result import present_kernel_result
from django_spec_mcp.handlers.principal_of import principal_of
from django_spec_mcp.handlers.raw_values_request import raw_values_request
from django_spec_mcp.handlers.seat import seat
from django_spec_mcp.handlers.tool_result import tool_result
from django_spec_mcp.handlers.types.caller_hooks import CallerHooks
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.utils import apply_tool_server_arguments
from django_spec_mcp.handlers.without_raw_values import without_raw_values
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.tool_registry import ToolRegistry
from django_spec_mcp.schema.types.agent_conventions import AgentConventions


def call_kernel_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    user: Any,
    request: Any,
    config: MCPConfig,
    conventions: AgentConventions,
    pool_seeds: PoolSeeds,
    request_classes: dict[tuple[type, frozenset[str]], type],
    exception_map: Mapping[type[Exception], ExceptionHandler],
    tools: ToolRegistry,
    caller_hooks: CallerHooks,
) -> ToolResult:
    """The in-process ``call_tool`` of the tool ``name``, through ``dispatch``."""
    refused = impersonation_refusal(user)
    if refused is not None:
        raise refused
    binding = tools.get(name)
    if binding is None and caller_hooks.tool_gate is None:
        raise _unknown_tool(name)
    if request is not None:
        request = copy_request(request, request_classes)
        vars(request).pop("mcp_token", None)
    else:
        request = HttpRequest()
        request.method = "POST"
    request = seat(request, principal_of(user))
    entries = ask_call_context_base(caller_hooks.call_context_base, request, TokenInfo(user=user))
    context = call_context(request, name, base=entries)
    if binding is None:
        raise _unknown_tool(name)
    if not admits_tool(caller_hooks.tool_gate, binding, dict(context)):
        raise _unknown_tool(name)
    sent = MappingProxyType(dict(arguments))
    arguments = apply_tool_server_arguments(binding, arguments, dispatch_context=context)
    dispatched, page = page_request(binding, arguments, config)
    try:
        admission = admit_kernel_call(
            binding,
            without_raw_values(binding, dispatched),
            user=user,
            config=config,
            pool_seeds=pool_seeds,
            unknown_arguments=binding.unknown_arguments,
            context=context,
        )
        if found_no_row(admission):
            return not_found_result(binding)
        dispatched, projection = raw_values_request(binding, dispatched, admission)
        result = dispatch(
            binding.spec,
            principal=admission.principal,
            grant=admission.grant,
            seeds=admission.seeds,
            arguments=dispatched,
            pool_seeds=pool_seeds,
            unknown_arguments=binding.unknown_arguments,
            call_context=admission.call_context,
        )
    except Exception as exc:
        handler = exception_handler_for(exc, exception_map)
        if handler is not None:
            return answer_mapped_exception(handler, exc, tool=name, arguments=sent, config=config)
        denied = denial_as_tool_error(exc, binding, config)
        if denied is not None:
            return denied
        if not isinstance(exc, DispatchError | ServiceError):
            raise
        scene = KernelRefusalScene(
            arguments=arguments,
            config=config,
            conventions=conventions,
            denials_as_tool_errors=denies_as_tool_errors(binding, config),
        )
        answer = answer_kernel_refusal(exc, scene)
        if not isinstance(answer, ToolResult):
            raise
        return answer
    if result.kind == "not_found":
        return not_found_result(binding)
    bounded = bound_unpaginated_rows(
        binding, result, page, config, sent=sent, exception_map=exception_map
    )
    if isinstance(bounded, ToolResult):
        return bounded
    payload: Any = present_kernel_result(
        binding,
        bounded,
        page,
        projection=projection,
        arguments=arguments,
        sent=sent,
        config=config,
        conventions=conventions,
        exception_map=exception_map,
        tools=tools,
        caller_hooks=caller_hooks,
        call_context=admission.call_context,
    )
    if isinstance(payload, ToolResult):
        return payload
    return tool_result(binding, payload, config=config)


def _unknown_tool(name: str) -> KeyError:
    """What ``call_tool`` raises for a name this caller has no tool under, hidden or not."""
    return KeyError(f"No tool registered under {name!r}.")


__all__ = ["call_kernel_tool"]
