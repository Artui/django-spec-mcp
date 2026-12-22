from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from django_spec_mcp._compat.reject_awaitable import reject_awaitable
from django_spec_mcp.observability.get_logger import get_logger
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding

# The name operators already filter on, from before this module was split out.
logger = get_logger("django_spec_mcp.handlers.kernel_utils")


def admits_tool(
    hook: Callable[[KernelToolBinding, Mapping[str, Any]], Any] | None,
    binding: KernelToolBinding,
    asked_under: Mapping[str, Any],
) -> bool:
    """Whether a server's ``tool_gate`` shows a caller ``binding``; one that fails hides it."""
    if hook is None:
        return True
    try:
        answer = reject_awaitable(
            hook(binding, asked_under),
            call="tool_gate",
            remedy="Make it a plain 'def'; the async transport runs it in a thread.",
            hazard="read as a truth value, it would show every caller the tool.",
        )
        if not isinstance(answer, bool):
            raise TypeError(f"tool_gate returned {type(answer).__name__}, not a bool.")
    except Exception:
        logger.exception("tool_gate failed, so tool %r is hidden from this caller", binding.name)
        return False
    return answer


__all__ = ["admits_tool"]
