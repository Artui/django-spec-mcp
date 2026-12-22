from __future__ import annotations

from typing import Any

from django_service_specs import (
    DispatchError,
    DispatchResult,
    ServiceError,
    ServiceValidationError,
    coerce_flat,
    dispatch,
    present,
)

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


def read_kernel_resource(
    binding: KernelResourceBinding,
    uri: str,
    variables: dict[str, str],
    admission: KernelAdmission,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """Read a kernel resource through ``dispatch``, once the read's gates have answered."""
    if found_no_row(admission):
        missing = DispatchResult(kind="not_found")
        return resource_read_result(binding, uri, missing, None, context)
    try:
        result = dispatch(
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
            payload = present(binding.spec, result)
        except ServiceValidationError as exc:
            return resource_presentation_refusal(exc, binding, variables, context.config)
        payload = cut_result(context.caller_hooks.result_cut, binding, payload, ran_under(result))
    return resource_read_result(binding, uri, result, payload, context)


__all__ = ["read_kernel_resource"]
