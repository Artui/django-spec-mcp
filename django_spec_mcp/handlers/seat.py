from __future__ import annotations

from typing import Any

from django_service_specs import Impersonating


def seat(request: Any, principal: Any) -> Any:
    """Set ``principal``, an impersonation's subject, as ``request``'s user, sync and async."""
    user = principal.subject if isinstance(principal, Impersonating) else principal

    async def auser() -> Any:
        return user

    request.user = user
    request.auser = auser
    return request


__all__ = ["seat"]
