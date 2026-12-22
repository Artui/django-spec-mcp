from __future__ import annotations

from typing import Any

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.handlers.impersonator_of import impersonator_of
from django_spec_mcp.handlers.server_filled_names import SERVER_FILLED_NAMES


def server_filled(request: Any, token: TokenInfo) -> dict[str, Any]:
    """The pool entries of ``SERVER_FILLED_NAMES``, for a ``request`` already the caller's."""
    filled = (request, request.user, impersonator_of(token.user))
    return dict(zip(SERVER_FILLED_NAMES, filled, strict=True))


__all__ = ["server_filled"]
