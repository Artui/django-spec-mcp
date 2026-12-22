from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    PoolSeeds,
    authorize_without_arguments,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.unguarded_grant import unguarded_grant
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def admits_without_arguments(
    binding: KernelToolBinding | KernelResourceBinding,
    principal: Any,
    *,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether ``binding``'s spec lets ``principal`` past its checks, asked with no arguments."""
    grant = unguarded_grant(binding, principal, config)
    if grant is None and binding.spec.permissions is None:
        return False
    try:
        authorize_without_arguments(
            binding.spec,
            principal,
            grant=grant,
            call_context=call_context,
            pool_seeds=pool_seeds,
        )
    except ImproperlyConfigured:
        raise
    except Exception:
        return False
    return True


__all__ = ["admits_without_arguments"]
