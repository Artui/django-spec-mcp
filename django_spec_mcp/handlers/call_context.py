from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_service_specs import (
    build_call_context,
)

from django_spec_mcp.types.mcp_transport import MCP_TRANSPORT


def call_context(
    request: Any, action: str, *, base: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The ``call_context`` one kernel dispatch receives, over the caller's ``base`` entries."""
    return build_call_context(MCP_TRANSPORT, base=base, request=request, action=action)


__all__ = ["call_context"]
