from __future__ import annotations

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.utils import (
    resolve_bound,
)
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def denies_as_tool_errors(binding: KernelToolBinding, config: MCPConfig) -> bool:
    """Whether ``binding`` answers a denial after its scopes as a result, else the server does."""
    return bool(resolve_bound(binding.denials_as_tool_errors, config.denials_as_tool_errors))


__all__ = ["denies_as_tool_errors"]
