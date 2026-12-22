from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from django.core.exceptions import ImproperlyConfigured

from django_spec_mcp._compat.reject_awaitable import reject_awaitable
from django_spec_mcp.auth.types.token_info import TokenInfo

# Sent to a task's client as its ``status_message``, so it carries nothing of the cause.
_BASE_FAULT: str = "The server's call_context_base failed, or returned something not a Mapping."


def ask_call_context_base(
    hook: Callable[[Any, TokenInfo], Any] | None, request: Any, token: TokenInfo
) -> dict[str, Any] | None:
    """What a server's ``call_context_base`` answers for a caller, a failure of it a fault."""
    if hook is None:
        return None
    try:
        answer = reject_awaitable(
            hook(request, token),
            call="call_context_base",
            remedy="Make it a plain 'def'; the async transport runs it in a thread.",
            hazard="its entries would be missing from every call_context.",
        )
        if not isinstance(answer, Mapping):
            raise TypeError(f"It returned {type(answer).__name__}, not a Mapping.")
        return dict(answer)
    except Exception as exc:
        raise ImproperlyConfigured(_BASE_FAULT) from exc


__all__ = ["ask_call_context_base"]
