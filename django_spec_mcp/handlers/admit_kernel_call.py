from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from django_service_specs import (
    CallSeeds,
    DispatchError,
    Grant,
    InvalidArguments,
    NotPermitted,
    PoolSeeds,
    ServiceError,
    UnknownArguments,
    check_call,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.exception_handler_for import exception_handler_for
from django_spec_mcp.handlers.kernel_denials import KERNEL_DENIALS
from django_spec_mcp.handlers.principal_of import principal_of
from django_spec_mcp.handlers.refuses_without_arguments import refuses_without_arguments
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.handlers.unguarded_grant import unguarded_grant
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def admit_kernel_call(
    binding: KernelToolBinding | KernelResourceBinding,
    arguments: dict[str, Any],
    *,
    user: Any,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    unknown_arguments: UnknownArguments,
    context: dict[str, Any],
    exception_map: Mapping[type[Exception], ExceptionHandler] = MappingProxyType({}),
) -> KernelAdmission:
    """Ask a kernel spec's class-level checks about a call before the transport acts on it."""
    principal: Any = principal_of(user)
    unchecked = unguarded_grant(binding, principal, config)
    keywords: dict[str, Any] = {"pool_seeds": pool_seeds, "call_context": context}
    grant: Grant | None = unchecked
    seeds: CallSeeds | None = None
    left: Exception | None = None
    try:
        checked = check_call(
            binding.spec,
            principal=principal,
            arguments=arguments,
            grant=unchecked,
            unknown_arguments=unknown_arguments,
            **keywords,
        )
        _arguments, grant = checked
        seeds = checked.seeds
    except KERNEL_DENIALS:
        raise
    except InvalidArguments as refusal:
        if not refusal.after_authorize and refuses_without_arguments(
            binding, principal, config=config, pool_seeds=pool_seeds, call_context=context
        ):
            raise NotPermitted() from None
        left = refusal
    except (DispatchError, ServiceError) as refusal:
        left = refusal
    except Exception as exc:
        if exception_handler_for(exc, exception_map) is None:
            raise
        left = exc
    return KernelAdmission(
        principal=principal, grant=grant, call_context=context, seeds=seeds, refusal=left
    )


__all__ = ["admit_kernel_call"]
