from __future__ import annotations

from typing import Any

from django_service_specs import (
    ServiceSpec,
    operation_affordances,
)

from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def asked_specs(binding: KernelToolBinding) -> tuple[ServiceSpec, ...]:
    """The specs a pass asks about for ``binding``: none when ``always_listed``."""
    return () if binding.always_listed else _gating_specs(binding)


def _gating_specs(binding: KernelToolBinding) -> tuple[ServiceSpec, ...]:
    """The service specs whose operation conditions gate *every* call of ``binding``."""
    specs: tuple[Any, ...] = (binding.spec,)
    return tuple(spec for spec in specs if operation_affordances(spec))


__all__ = ["asked_specs"]
