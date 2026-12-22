from __future__ import annotations

from typing import Any

from django_service_specs import (
    RAW_VALUES_ARGUMENT,
)

from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def without_raw_values(binding: KernelToolBinding, arguments: dict[str, Any]) -> dict[str, Any]:
    """``arguments`` as the spec's checks are asked of them, even where ``raw_values`` is wrong."""
    if not binding.audience_projection.offers_raw_values():
        return arguments
    return {name: value for name, value in arguments.items() if name != RAW_VALUES_ARGUMENT}


__all__ = ["without_raw_values"]
