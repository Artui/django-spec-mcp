from __future__ import annotations

from typing import Any

from django_service_specs import (
    PoolSeeds,
    server_owned_keys,
)

from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def admitted_arguments(
    binding: KernelToolBinding, pool_seeds: PoolSeeds, dispatch_context: dict[str, Any]
) -> frozenset[str]:
    """The argument names a client may answer an ``AdditionalInputRequired`` under."""
    owned = server_owned_keys(binding.spec, pool_seeds=pool_seeds, call_context=dispatch_context)
    return frozenset(binding.spec.parameters(call_context=dispatch_context).names()) - (
        binding.server_arguments.names() | owned
    )


__all__ = ["admitted_arguments"]
