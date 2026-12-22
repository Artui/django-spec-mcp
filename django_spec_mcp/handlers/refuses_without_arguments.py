from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django_service_specs import (
    PoolSeeds,
    SelectorSpec,
    ServiceSpec,
    authorize_without_arguments,
    checks_read_arguments,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.admits_without_arguments import admits_without_arguments
from django_spec_mcp.handlers.kernel_denials import KERNEL_DENIALS
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def refuses_without_arguments(
    binding: KernelToolBinding | KernelResourceBinding,
    principal: Any,
    *,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether the spec's checks refuse a call whose arguments failed their shape."""
    spec = binding.spec
    if spec.context_arguments is None or spec.permissions is None:
        return not admits_without_arguments(
            binding, principal, config=config, pool_seeds=pool_seeds, call_context=call_context
        )
    return any(
        _check_refuses(spec.derive(permissions=[check]), principal, pool_seeds, call_context)
        for check in spec.permissions
    )


def _check_refuses(
    asked: ServiceSpec | SelectorSpec,
    principal: Any,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether ``asked``'s one check refuses, where one waiting for the arguments has not yet."""
    try:
        authorize_without_arguments(
            asked, principal, call_context=call_context, pool_seeds=pool_seeds
        )
    except ImproperlyConfigured:
        raise
    except (*KERNEL_DENIALS, PermissionDenied):
        return True
    except Exception:
        return not checks_read_arguments(asked)
    return False


__all__ = ["refuses_without_arguments"]
