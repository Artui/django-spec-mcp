from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.core.exceptions import ImproperlyConfigured

from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.subscriptions.render_invalidations import render_invalidations


def render_uncut(
    binding: KernelToolBinding,
    arguments: Mapping[str, Any],
    context: MCPCallContext,
    uncut: list[tuple[str, ...]],
    payload: Any,
) -> None:
    """Keep in ``uncut`` the URIs an opted-in binding announces of ``payload``, and no more."""
    if (
        not binding.invalidates_may_reveal_cut_fields
        or context.subscriptions is None
        or not isinstance(payload, Mapping)
    ):
        return
    fields = {"structuredContent": dict(payload)}
    try:
        uris = render_invalidations(binding.invalidates, payload=fields, arguments=arguments)
    except Exception:
        raise ImproperlyConfigured(
            f"Tool {binding.name!r}: an invalidates= address could not be rendered."
        ) from None
    uncut.append(uris)


__all__ = ["render_uncut"]
