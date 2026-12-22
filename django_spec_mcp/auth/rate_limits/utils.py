from __future__ import annotations

import hashlib
from typing import Any

from django.http import HttpRequest
from django_service_specs import ActingFor, Impersonating

from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.auth.types.token_info import TokenInfo


def default_key(request: HttpRequest, token: TokenInfo) -> str:
    """The user, else the remote address; several people are digested to fit a memcached key."""
    if isinstance(token.user, (ActingFor, Impersonating)):
        return f"people:{hashlib.sha256(principal_for_token(token).encode()).hexdigest()}"
    user_id: Any = getattr(token.user, "id", None)
    if user_id is not None:
        return f"u:{user_id}"
    return f"ip:{request.META.get('REMOTE_ADDR', 'unknown')}"


def require_positive(name: str, value: float) -> None:
    """Refuse a limiter bound that is zero or negative, naming the argument."""
    if value <= 0:
        raise ValueError(f"{name} must be positive")


__all__ = ["default_key", "require_positive"]
