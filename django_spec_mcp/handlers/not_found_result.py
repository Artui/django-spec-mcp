from __future__ import annotations

from django_service_specs import (
    SelectorKind,
)

from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def not_found_result(binding: KernelToolBinding) -> ToolResult:
    """A ``not_found`` dispatch result as the tool's ``not_found`` error result."""
    if binding.kind is SelectorKind.LIST:
        return build_error_tool_result(f"{binding.name}: not found", error_type="not_found")
    return build_error_tool_result(
        f"{binding.name}: no matching instance found", error_type="not_found"
    )


__all__ = ["not_found_result"]
