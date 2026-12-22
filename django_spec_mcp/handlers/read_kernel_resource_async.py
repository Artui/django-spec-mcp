from __future__ import annotations

from typing import Any

from django_service_specs import (
    DispatchError,
    DispatchResult,
    FileResult,
    ServiceError,
    ServiceValidationError,
    adispatch,
    apresent,
    coerce_flat,
)

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.cut_result import cut_result
from django_spec_mcp.handlers.found_no_row import found_no_row
from django_spec_mcp.handlers.ran_under import ran_under
from django_spec_mcp.handlers.resource_presentation_refusal import resource_presentation_refusal
from django_spec_mcp.handlers.resource_read_result import resource_read_result
from django_spec_mcp.handlers.resource_refusal import resource_refusal
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding


async def read_kernel_resource_async(
    binding: KernelResourceBinding,
    uri: str,
    variables: dict[str, str],
    admission: KernelAdmission,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """Async sibling of ``read_kernel_resource``, through ``adispatch``."""
    if found_no_row(admission):
        missing = DispatchResult(kind="not_found")
        return resource_read_result(binding, uri, missing, None, context)
    try:
        result = await adispatch(
            binding.spec,
            principal=admission.principal,
            grant=admission.grant,
            seeds=admission.seeds,
            arguments=coerce_flat(
                binding.spec.parameters(call_context=admission.call_context), variables
            ),
            pool_seeds=context.pool_seeds,
            call_context=admission.call_context,
        )
    except (DispatchError, ServiceError) as exc:
        return resource_refusal(
            exc,
            KernelRefusalScene(
                arguments=variables, config=context.config, conventions=context.conventions
            ),
        )
    payload: Any = None
    if result.kind != "not_found":
        try:
            payload = await apresent(binding.spec, result)
        except ServiceValidationError as exc:
            return resource_presentation_refusal(exc, binding, variables, context.config)
        hook = context.caller_hooks.result_cut
        if hook is not None:
            payload = await acall(cut_result, hook, binding, payload, ran_under(result))
    if isinstance(payload, FileResult):
        return await acall(resource_read_result, binding, uri, result, payload, context)
    return resource_read_result(binding, uri, result, payload, context)


__all__ = ["read_kernel_resource_async"]
