from __future__ import annotations

from typing import Any

from django_service_specs import (
    InvalidArguments,
    UnknownArguments,
    coerce_flat,
)

from django_spec_mcp.handlers.admit_kernel_call import admit_kernel_call
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.kernel_denials import KERNEL_DENIALS
from django_spec_mcp.handlers.resource_refusal import resource_refusal
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding


def admit_kernel_read(
    binding: KernelResourceBinding, variables: dict[str, str], context: MCPCallContext
) -> KernelAdmission | JsonRpcError:
    """``admit_kernel_call`` for a ``resources/read``, a denial as its answer."""
    dispatched = caller_context(context, binding.name)
    arguments: dict[str, Any]
    try:
        arguments = coerce_flat(binding.spec.parameters(call_context=dispatched), variables)
    except InvalidArguments:
        arguments = dict(variables)
    try:
        return admit_kernel_call(
            binding,
            arguments,
            user=context.token.user,
            config=context.config,
            pool_seeds=context.pool_seeds,
            unknown_arguments=UnknownArguments.REJECT,
            context=dispatched,
        )
    except KERNEL_DENIALS as exc:
        return resource_refusal(
            exc,
            KernelRefusalScene(
                arguments=variables, config=context.config, conventions=context.conventions
            ),
        )


__all__ = ["admit_kernel_read"]
