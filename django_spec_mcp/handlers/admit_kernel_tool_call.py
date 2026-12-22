from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied

from django_spec_mcp.handlers.admit_kernel_call import admit_kernel_call
from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.denial_as_tool_error import denial_as_tool_error
from django_spec_mcp.handlers.denies_as_tool_errors import denies_as_tool_errors
from django_spec_mcp.handlers.kernel_denials import KERNEL_DENIALS
from django_spec_mcp.handlers.on_the_wire import on_the_wire
from django_spec_mcp.handlers.page_request import page_request
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.without_raw_values import without_raw_values
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def admit_kernel_tool_call(
    binding: KernelToolBinding,
    arguments: dict[str, Any],
    context: MCPCallContext,
    dispatch_context: dict[str, Any],
) -> KernelAdmission | JsonRpcError | dict[str, Any]:
    """``admit_kernel_call`` for a ``tools/call`` over the wire, a denial as its answer."""
    dispatched, _page = page_request(binding, arguments, context.config)
    scene = KernelRefusalScene(
        arguments=arguments,
        config=context.config,
        conventions=context.conventions,
        denials_as_tool_errors=denies_as_tool_errors(binding, context.config),
    )
    try:
        return admit_kernel_call(
            binding,
            without_raw_values(binding, dispatched),
            user=context.token.user,
            config=context.config,
            pool_seeds=context.pool_seeds,
            unknown_arguments=binding.unknown_arguments,
            context=dispatch_context,
            exception_map=context.exception_map,
        )
    except KERNEL_DENIALS as exc:
        return on_the_wire(answer_kernel_refusal(exc, scene))
    except PermissionDenied as exc:
        denied = denial_as_tool_error(exc, binding, context.config)
        if denied is None:
            raise
        return denied.to_dict()


__all__ = ["admit_kernel_tool_call"]
