from __future__ import annotations

from typing import Any

from django_service_specs import (
    Grant,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig


def unguarded_grant(binding: Any, principal: Any, config: MCPConfig) -> Grant | None:
    """The ``Grant`` an unguarded kernel binding is dispatched under, or ``None``."""
    if binding.unguarded and not config.require_tool_permissions:
        return Grant(binding.spec, principal)
    return None


__all__ = ["unguarded_grant"]
