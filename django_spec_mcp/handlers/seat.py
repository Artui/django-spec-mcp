from __future__ import annotations

from typing import Any


def seat(request: Any, principal: Any) -> Any:
    """Set ``principal`` as ``request``'s user, for its sync and async readers both."""

    async def auser() -> Any:
        return principal

    request.user = principal
    request.auser = auser
    return request


__all__ = ["seat"]
