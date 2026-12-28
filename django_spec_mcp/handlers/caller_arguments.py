from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


def caller_arguments(
    params: dict[str, Any], prior: ResolvedInput, context: MCPCallContext
) -> Mapping[str, Any]:
    """What the caller sent, its accepted answers included, before the server bound a value."""
    sent = context.task_arguments
    if sent is None:
        sent = params.get("arguments") or {}
    return MappingProxyType({**sent, **prior.carried})


__all__ = ["caller_arguments"]
