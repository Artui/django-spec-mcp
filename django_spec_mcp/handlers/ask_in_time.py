from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import Any

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    run_with_deadline,
    time_left,
)


async def ask_in_time(context: MCPCallContext, ask: Callable[..., Any], *args: Any) -> Any:
    """``ask`` a hook in a thread, within what the server's deadline has left, and count it."""
    started = monotonic()
    try:
        seconds = time_left(context.config.dispatch_timeout, context)
        return await run_with_deadline(acall(ask, *args), seconds)
    finally:
        context.entries.spent += monotonic() - started


__all__ = ["ask_in_time"]
