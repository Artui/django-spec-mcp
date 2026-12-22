from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from asgiref.sync import sync_to_async

from django_spec_mcp.handlers.announce_invalidations import announce_invalidations
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


async def announce_invalidations_async(
    binding: Any,
    result: Any,
    arguments: Mapping[str, Any],
    context: MCPCallContext,
    uncut: Sequence[tuple[str, ...]],
) -> None:
    """The async transport's route to the same function."""
    await sync_to_async(announce_invalidations, thread_sensitive=True)(
        binding, result, arguments, context, uncut
    )


__all__ = ["announce_invalidations_async"]
