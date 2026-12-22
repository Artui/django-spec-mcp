from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.principal_of import principal_of
from django_spec_mcp.handlers.seat import seat


def carry_token(request: Any, token: Any) -> Any:
    """Make ``request`` the caller's: the token on it, and its principal as the user."""
    request.mcp_token = token
    return seat(request, principal_of(token.user))


__all__ = ["carry_token"]
